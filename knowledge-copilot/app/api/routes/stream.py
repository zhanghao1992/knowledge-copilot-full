"""第 10 周 SSE 流式图问答接口：POST + Bearer + 逐帧事件。

分层位置：routes 层，只做 HTTP——鉴权、算 thread_id、拼 GraphDeps、把
GraphService.stream() 产出的 (事件名, payload) 翻译成 SSE 帧并发给客户端。
图的节点/边在 services/graph_agent.py，帧格式在 services/sse.py，
流式模型客户端在 services/tool_stream.py；本文件不写任何业务逻辑。

两个端点：
  POST /api/v1/graph/chat/stream    发起一轮（可选带 thread_id 续接）
  POST /api/v1/graph/resume/stream  给暂停中的 thread 审批结果，在同一对话继续

为什么用 POST 而不是原生 EventSource：EventSource 只支持 GET 且不能带自定义
Authorization 头，而这里要发 JSON body + Bearer token（课程坑 1）。前端因此在
W10 手写 fetch + ReadableStream。

安全与协议要点：
- thread_id 统一经 `_thread_key` 加 `u{user_id}:` 前缀，跨用户读不到别人的 checkpoint；
- 身份仍只来自 JWT，模型参数里没有 user_id；
- 响应头一旦发出（200 + text/event-stream）就不能改状态码，所有流中错误走
  `event: error`（课程坑 4）；
- `X-Accel-Buffering: no` + `Cache-Control: no-cache` 防 Nginx / 网关把整段响应
  缓冲到结束才吐（课程坑 10，联调时"不逐字出现"先怀疑这一层）。
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app import schemas
from app.api.deps import get_current_user, get_db
from app.api.routes.graph import _thread_key, get_graph_service
from app.core.errors import AppError
from app.models import User
from app.services import sse
from app.services.graph_agent import GraphDeps, GraphService
from app.services.tool_client import ToolCallingLLM, get_tool_llm
from app.services.tool_stream import StreamingToolLLM, get_stream_tool_llm
from app.services.tools import ToolContext

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/graph", tags=["graph-stream"])

# 帧类型 → sse.py 的构造函数。集中一张表，新增事件时不会漏掉路由层。
_FRAME_BUILDERS: dict[str, Any] = {
    sse.EVENT_TOKEN: lambda p: sse.token_frame(p.get("delta", "")),
    sse.EVENT_SOURCES: lambda p: sse.sources_frame(p.get("sources") or []),
    sse.EVENT_TOOL: lambda p: sse.tool_frame(
        node=p.get("node", ""),
        status=p.get("status", "done"),
        iteration=int(p.get("iteration", 0)),
        tool=p.get("tool"),
        detail=p.get("detail", ""),
    ),
    sse.EVENT_INTERRUPT: lambda p: sse.interrupt_frame(
        {k: v for k, v in p.items() if k != "thread_id"}, p.get("thread_id", "")
    ),
    sse.EVENT_ERROR: lambda p: sse.error_frame(
        p.get("code", "graph_error"), p.get("message", "流式执行失败")
    ),
    sse.EVENT_DONE: lambda p: sse.done_frame(
        finish_reason=p.get("finish_reason", "stop"),
        prompt_tokens=(p.get("usage") or {}).get("prompt_tokens", 0),
        completion_tokens=(p.get("usage") or {}).get("completion_tokens", 0),
        iterations=int(p.get("iterations", 0)),
        steps=p.get("steps") or [],
    ),
}


def _stream_deps(
    db: AsyncSession,
    user: User,
    llm: ToolCallingLLM,
    stream_llm: StreamingToolLLM,
    *,
    prefetch: bool = False,
) -> GraphDeps:
    """流式请求专属的 GraphDeps：同时给非流式与流式两个客户端。

    非流式 llm 仍然要传：图里 `agent` 之外的节点不需要，但 GraphDeps 契约要求；
    更重要的是若上游流式客户端不可用，节点能降级回非流式而不至于空白。
    """

    return GraphDeps(
        llm=llm,
        ctx=ToolContext(db=db, user=user),
        prefetch=prefetch,
        stream_llm=stream_llm,
    )


async def _event_stream(
    *,
    request: Request,
    service: GraphService,
    deps: GraphDeps,
    thread_id: str,
    message: str | None,
    resume_decision: str | None,
    max_rounds: int,
    model: str,
    resumed: bool,
) -> AsyncIterator[str]:
    """把图的事件流逐条包成 SSE 帧；每帧前检查客户端是否还在。

    断连取消（课程坑 3）：前端 AbortController.abort() 会关闭 HTTP 连接，
    Starlette 在往已关闭的 socket 写下一帧时抛断开异常，同时会取消本生成器；
    CancelledError 沿 `graph.astream` → `stream_with_tools` → AsyncOpenAI 的
    async for 一路冒泡，SDK 关闭底层模型流，服务器不再为离开的用户烧 token。
    这里额外的 `is_disconnected()` 检查是为了在「生成器还没轮到 yield」时也能
    尽早退出，并留下一条可观测日志。
    """

    yield sse.meta_frame(thread_id, model=model, resumed=resumed)
    try:
        async for kind, payload in service.stream(
            deps=deps,
            thread_id=thread_id,
            message=message,
            resume_decision=resume_decision,
            max_rounds=max_rounds,
        ):
            if await request.is_disconnected():
                logger.info("SSE client disconnected, stopping graph: thread=%s", thread_id)
                return
            builder = _FRAME_BUILDERS.get(kind)
            if builder is not None:
                yield builder(payload)
    except AppError as exc:
        # 鉴权/参数类 AppError：流已开始，同样只能进事件流。
        yield sse.error_frame(exc.code, exc.message)
    except Exception as exc:  # noqa: BLE001 流式错误绝不能变成 500
        logger.exception("SSE stream failed: thread=%s", thread_id)
        yield sse.error_frame("stream_error", f"{type(exc).__name__}: {exc}")


def _streaming_response(gen: AsyncIterator[str]) -> StreamingResponse:
    """统一的 SSE 响应头：禁缓存、禁代理缓冲、保持连接。

    `X-Accel-Buffering: no` 是给 Nginx 看的；Vite 开发代理不缓冲，但生产网关
    默认会把 text/event-stream 攒到结束，用户会以为"打字机坏了"。
    """

    return StreamingResponse(
        gen,
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/chat/stream")
async def graph_chat_stream(
    body: schemas.GraphChatIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    llm: ToolCallingLLM = Depends(get_tool_llm),
    stream_llm: StreamingToolLLM = Depends(get_stream_tool_llm),
    service: GraphService = Depends(get_graph_service),
) -> StreamingResponse:
    """POST /api/v1/graph/chat/stream：流式跑图，逐帧推 token/tool/interrupt/done。

    需登录（401）、入参非法 422 —— 这两类错误发生在响应头之前，仍走正常 HTTP
    状态码；一旦开始推流，后续错误一律是 `event: error`。
    """

    key = _thread_key(current_user.id, body.thread_id)
    deps = _stream_deps(db, current_user, llm, stream_llm, prefetch=body.prefetch)
    return _streaming_response(
        _event_stream(
            request=request,
            service=service,
            deps=deps,
            thread_id=key,
            message=body.message,
            resume_decision=None,
            max_rounds=body.max_rounds,
            model=llm_model_name(),
            resumed=False,
        )
    )


@router.post("/resume/stream")
async def graph_resume_stream(
    body: schemas.GraphResumeIn,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    llm: ToolCallingLLM = Depends(get_tool_llm),
    stream_llm: StreamingToolLLM = Depends(get_stream_tool_llm),
    service: GraphService = Depends(get_graph_service),
) -> StreamingResponse:
    """POST /api/v1/graph/resume/stream：流式恢复审批，事件与首轮同一套协议。

    前端确认卡片必须把首轮 `meta.thread_id` 原样带回：checkpoint 按 thread 索引，
    换一个 id 就找不到暂停点（课程坑 9）。没有待审批点时先查快照，返回 400。
    """

    key = _thread_key(current_user.id, body.thread_id)
    deps = _stream_deps(db, current_user, llm, stream_llm)
    snap = await service.snapshot(deps=deps, thread_id=key)
    if "confirm" not in snap["next"]:
        raise AppError("no_pending_interrupt", "该会话没有待确认的操作", 400)
    return _streaming_response(
        _event_stream(
            request=request,
            service=service,
            deps=deps,
            thread_id=key,
            message=None,
            resume_decision=body.decision,
            max_rounds=6,
            model=llm_model_name(),
            resumed=True,
        )
    )


def llm_model_name() -> str:
    """meta 帧里回显模型名；只取配置，不发起任何网络请求。"""

    from app.core.config import settings

    return settings.llm_model
