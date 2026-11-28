"""第 9 周图编排 Agent 的 HTTP 接口：发起、审批恢复、查看快照。

分层位置：routes 层，只做 HTTP——解析请求体、取 JWT 身份、拼 GraphDeps、调用
GraphService 并序列化。图的节点/边/checkpoint 全在 services/graph_agent.py。

安全：thread_id 不是用户传什么就用什么。checkpoint 是「状态主键」，若前端能直接
指定别人的 thread，就能读/续别人的会话；这里统一加 `u{user_id}:` 前缀，
等价于 W4 的属主隔离、W6 向量库的 where owner（课程坑 4）。
身份仍然只从 get_current_user 取，模型参数里没有 user_id。
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app import schemas
from app.api.deps import get_current_user, get_db
from app.core.errors import AppError
from app.models import User
from app.services.graph_agent import GraphDeps, GraphService
from app.services.tool_client import ToolCallingLLM, get_tool_llm
from app.services.tools import ToolContext

router = APIRouter(prefix="/graph", tags=["graph"])


def _thread_key(user_id: int, thread_id: str | None) -> str:
    """把前端的会话 id 收敛成「用户隔离 + 稳定」的 checkpoint 主键。

    不传就新开一个；同一个 thread_id 在同一用户下可跨请求、跨进程续接，
    换用户则落到完全不同的命名空间。

    幂等：chat 对外回的是「已加前缀」的完整 key，resume / state 会原样带回；
    若再拼一次前缀就成了 `u1:u1:xxx`，会找不到原 checkpoint（实测踩过的坑）。
    """

    prefix = f"u{user_id}:"
    if thread_id and thread_id.startswith(prefix):
        return thread_id
    return f"{prefix}{thread_id or uuid.uuid4().hex[:12]}"


def get_graph_service(request: Request) -> GraphService:
    """FastAPI 依赖：拿进程级 checkpointer，包成每次请求可用的 GraphService。

    生产由 main.py 的 lifespan 注入 AsyncSqliteSaver（跨进程持久化）；
    若没跑 lifespan（如部分单元测试）则退化成 InMemorySaver 并缓存到 app.state，
    保证接口可用，但此时状态不落盘——这个差异在 WEEK9-NOTES 里明确记着。
    """

    saver = getattr(request.app.state, "graph_checkpointer", None)
    if saver is None:
        from langgraph.checkpoint.memory import InMemorySaver

        saver = InMemorySaver()
        request.app.state.graph_checkpointer = saver
    return GraphService(saver)


def _deps(
    db: AsyncSession,
    user: User,
    llm: ToolCallingLLM,
    *,
    prefetch: bool = False,
) -> GraphDeps:
    """把请求级的 db session / JWT 身份 / LLM 客户端装进 GraphDeps（不进 state）。"""

    return GraphDeps(llm=llm, ctx=ToolContext(db=db, user=user), prefetch=prefetch)


@router.post("/chat", response_model=schemas.GraphChatOut)
async def graph_chat(
    body: schemas.GraphChatIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    llm: ToolCallingLLM = Depends(get_tool_llm),
    service: GraphService = Depends(get_graph_service),
) -> dict:
    """POST /api/v1/graph/chat：跑一次状态图，返回 done 或 interrupted。

    需登录（401）；入参非法 422。图内部错误不会变 500：agent 节点会把异常
    写进 state.error 并给出可解释的文案。
    """

    key = _thread_key(current_user.id, body.thread_id)
    result = await service.chat(
        deps=_deps(db, current_user, llm, prefetch=body.prefetch),
        thread_id=key,
        message=body.message,
        max_rounds=body.max_rounds,
    )
    # 对外只回不带用户前缀的短 id？这里直接回完整 key：前端原样带回即可续接，
    # 且前缀只是内部命名空间，不含敏感信息。
    return {
        "thread_id": result.thread_id,
        "status": result.status,
        "answer": result.answer,
        "steps": result.steps,
        "interrupt": result.interrupt,
        "iterations": result.iterations,
        "error": result.error,
    }


@router.post("/resume", response_model=schemas.GraphChatOut)
async def graph_resume(
    body: schemas.GraphResumeIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    llm: ToolCallingLLM = Depends(get_tool_llm),
    service: GraphService = Depends(get_graph_service),
) -> dict:
    """POST /api/v1/graph/resume：给暂停中的会话一个审批结果并继续。

    可以是几小时之后、另一个进程：checkpoint 里存着图停在哪、state 是什么，
    Command(resume=...) 靠同一个 thread_id 找回断点。找不到待审批点直接 400，
    避免对不存在/已完成的 thread 误触发一轮新执行。
    """

    key = _thread_key(current_user.id, body.thread_id)
    deps = _deps(db, current_user, llm)
    snap = await service.snapshot(deps=deps, thread_id=key)
    if "confirm" not in snap["next"]:
        raise AppError("no_pending_interrupt", "该会话没有待确认的操作", 400)
    result = await service.resume(deps=deps, thread_id=key, decision=body.decision)
    return {
        "thread_id": result.thread_id,
        "status": result.status,
        "answer": result.answer,
        "steps": result.steps,
        "interrupt": result.interrupt,
        "iterations": result.iterations,
        "error": result.error,
    }


@router.get("/state/{thread_id}", response_model=schemas.GraphStateOut)
async def graph_state(
    thread_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    llm: ToolCallingLLM = Depends(get_tool_llm),
    service: GraphService = Depends(get_graph_service),
) -> dict:
    """GET /api/v1/graph/state/{thread_id}：读 checkpoint 快照，观察图停在哪。"""

    key = _thread_key(current_user.id, thread_id)
    return await service.snapshot(deps=_deps(db, current_user, llm), thread_id=key)
