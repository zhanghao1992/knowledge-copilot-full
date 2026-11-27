"""第 8 周工具 Agent 的 HTTP 接口：POST /api/v1/agent/chat。

分层位置：routes 层，只懂 HTTP——解析请求体、声明鉴权与 LLM 依赖、把结果序列化成
AgentChatOut。工具循环在 services/tool_loop.py，工具实现在 services/tools.py，
数据库访问在 crud，本文件不写任何业务逻辑（沿用第 2 周的分层铁律）。

安全：身份只从 get_current_user(JWT) 取，经 ToolContext 传给工具；请求体里就算塞了
user_id 也会被 extra="ignore" 丢掉。工具参数由模型生成，但执行前一律 Pydantic 校验。
"""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app import schemas
from app.api.deps import get_current_user, get_db
from app.models import User
from app.services.tool_client import ToolCallingLLM, get_tool_llm
from app.services.tool_loop import run_tool_loop
from app.services.tools import ToolContext

router = APIRouter(prefix="/agent", tags=["agent"])


@router.post("/chat", response_model=schemas.AgentChatOut)
async def agent_chat(
    body: schemas.AgentChatIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    # 必须走 Depends：测试才能用 dependency_overrides 换成 FakeToolCallingLLM
    llm: ToolCallingLLM = Depends(get_tool_llm),
) -> dict:
    """POST /api/v1/agent/chat：让模型自主决定要不要调工具，返回答案与全过程。

    需登录（401）；入参非法 422。LLM 侧错误沿用统一错误信封；工具内部的失败不会
    变成 500，而是结构化回灌给模型（见 tools.execute_tool）。
    """

    ctx = ToolContext(db=db, user=current_user)
    result = await run_tool_loop(
        message=body.message,
        history=[m.model_dump() for m in body.history],
        ctx=ctx,
        llm=llm,
        max_iterations=body.max_iterations,
    )
    return {
        "answer": result.answer,
        "steps": [step.as_dict() for step in result.steps],
        "iterations": result.iterations,
        "prompt_tokens": result.prompt_tokens,
        "completion_tokens": result.completion_tokens,
        "model": result.model,
        "truncated": result.truncated,
    }
