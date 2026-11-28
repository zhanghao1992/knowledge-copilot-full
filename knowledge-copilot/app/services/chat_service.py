"""对话编排服务（第 5 周）：把「存库 → 拼 messages → 调模型 → 存回答」串起来。

路由只处理 HTTP，本模块承载多轮对话的业务链路；LLM 的具体调用在 services/llm.py。
关键点：模型无状态，多轮记忆 = 每次把历史消息从库里取出重新发给模型。
"""

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession

from app import crud
from app.core.errors import AppError
from app.models import Conversation, Message
from app.schemas import ChatOut
from app.services.llm import (
    SYSTEM_PROMPT,
    ChatResult,
    LLMClient,
    estimate_tokens,
)


def build_messages(history: list[Message]) -> list[dict[str, str]]:
    """system 提示词 + 按发生顺序排列的历史消息。

    参数：history 为库中按时间正序取出的 Message（user/assistant 交替）。
    返回：OpenAI 消息格式的 dict 列表，可直接传给 client.chat。

    关键心智模型：LLM 本身无状态、没有「会话」概念。所谓多轮记忆，就是
    服务端每次把完整历史重新发一遍——模型只看到这一次请求里的 messages。
    """

    messages = [{"role": "system", "content": SYSTEM_PROMPT}]
    messages += [{"role": m.role, "content": m.content} for m in history]
    return messages


async def single_turn(
    client: LLMClient, text: str, temperature: float | None
) -> ChatOut:
    """单轮对话：不落库、无历史，直接问直接答。

    参数：client 为注入的 LLM 客户端（真实/Fake 皆可）；temperature 为 None
    时用默认 0.3（略偏确定，适合问答而非创作）。
    返回：ChatOut，同时附 tiktoken 本地估算的输入 token，前端可与真实
    usage 对照感知「估算 ≠ 计费」。
    """

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": text},
    ]
    result = await client.chat(
        messages, temperature=temperature if temperature is not None else 0.3
    )
    return ChatOut(
        answer=result.content,
        model=result.model,
        finish_reason=result.finish_reason,
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
        estimated_prompt_tokens=estimate_tokens(text),
    )


async def reply_in_conversation(
    db: AsyncSession,
    conversation_id: int,
    user_id: int,
    text: str,
    client: LLMClient,
    temperature: float | None = None,
) -> tuple[Message, Message, ChatResult]:
    """多轮对话的完整链路（非流式）。

    1) 校验会话属于当前用户（否则 404，复用第 4 周属主隔离）；
    2) 存用户消息；
    3) 取全量历史拼 messages（system + user/assistant 交替）；
    4) 调模型；
    5) 存助手回答与真实 usage。

    注意第 2、3 步的顺序：先存用户消息再取历史，本轮提问才会包含在
    messages 里发给模型。
    异常：会话不存在或不属于该用户时抛 AppError(conversation_not_found, 404)
    ——返 404 而非 403，不向越权者泄露「这个 id 确实存在」。
    返回：(用户消息 ORM 对象, 助手消息 ORM 对象, 模型调用结果)。
    """

    convo = await crud.chat.get_conversation_for_user(db, conversation_id, user_id)
    if convo is None:
        raise AppError("conversation_not_found", "对话不存在", 404)

    user_msg = await crud.chat.add_message(db, conversation_id, "user", text)

    history = await crud.chat.list_messages(db, conversation_id)
    result = await client.chat(
        build_messages(history),
        temperature=temperature if temperature is not None else 0.3,
    )
    assistant_msg = await crud.chat.add_message(
        db,
        conversation_id,
        "assistant",
        result.content,
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
    )
    return user_msg, assistant_msg, result


# ---- 流式多轮：用独立短事务，避免在整个 SSE 期间占住一个请求级事务 -----------


async def prepare_stream_turn(
    db: AsyncSession, conversation_id: int, user_id: int, text: str
) -> tuple[Conversation, list[dict[str, str]], Message]:
    """流式开始前：校验属主（不合法直接抛 404，此时头还没发）、存用户消息、拼历史。

    返回：(会话 ORM 对象, 拼好的 messages, 已落库的用户消息)。
    必须在 SSE 响应头发出前完成：头一旦发出，错误就只能走 error 事件，
    无法再返回 401/404 这类 HTTP 状态码。
    """

    convo = await crud.chat.get_conversation_for_user(db, conversation_id, user_id)
    if convo is None:
        raise AppError("conversation_not_found", "对话不存在", 404)
    user_msg = await crud.chat.add_message(db, conversation_id, "user", text)
    history = await crud.chat.list_messages(db, conversation_id)
    return convo, build_messages(history), user_msg


async def persist_stream_reply(
    db: AsyncSession,
    conversation_id: int,
    content: str,
    prompt_estimate: int,
    usage: dict[str, int] | None = None,
) -> Message:
    """流结束后落库助手回答；有真实 usage 就优先用，没有才退回本地估算。

    W10 后半轮把 `include_usage` 那条收尾 chunk 接到了 usage_sink 里：
    真实 token 是计费依据，tiktoken 估算只用于上游不给 usage 时的兜底。
    """

    prompt_tokens = usage["prompt_tokens"] if usage else prompt_estimate
    completion_tokens = (
        usage["completion_tokens"] if usage else estimate_tokens(content)
    )
    return await crud.chat.add_message(
        db,
        conversation_id,
        "assistant",
        content,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
    )


async def stream_deltas(
    client: LLMClient, messages: list[dict[str, str]], temperature: float
) -> AsyncIterator[str]:
    """直接转发模型的增量文本；异常不在这里吞，交由路由包成 event: error。

    这是一个 async 生成器（带 yield 的 async 函数），路由侧
    ``async for delta in stream_deltas(...)`` 即可逐块产出 SSE data 行，
    前端用 ReadableStream/fetch 逐块渲染打字机效果。
    """

    async for delta in client.stream_chat(messages, temperature=temperature):
        yield delta
