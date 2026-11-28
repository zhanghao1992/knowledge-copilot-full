"""LLM 对话接口（第 5 周），全部受登录保护。

  POST /api/v1/chat                     单轮对话（不落库）
  POST /api/v1/chat/stream              单轮流式（SSE，先打通，周 10 前端接）
  POST /api/v1/chat/tags                结构化输出：摘要+标签+分类
  POST /api/v1/conversations            新建对话 -> 201
  GET  /api/v1/conversations            我的对话列表（分页）
  POST /api/v1/conversations/{id}/messages   在某对话里发消息（多轮，落库）
  GET  /api/v1/conversations/{id}/messages   看某对话的全部消息
  POST /api/v1/conversations/{id}/stream     多轮流式（SSE）

分层：本文件只解析请求、做鉴权、序列化；拼提示词/落 usage 等业务在 chat_service，
消息读写在 crud.chat，模型调用走 LLMClient（Depends 注入，测试可替换成假客户端）。
多轮的「无状态」原理：HTTP/模型本身不记对话，每轮都从库里取全量历史，
拼成 system + 历史消息 + 本轮新消息再发给模型，模型只当次可见上下文；
token 用量（usage）随消息落库，服务端重启也不影响后续轮次。
属主隔离与会话校验同第 4 周：访问别人的 conversation 一律 404。
"""

import asyncio
import json
import logging
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import crud, schemas
from app.api.deps import get_current_user, get_db
from app.core.errors import AppError
from app.db import get_session_factory
from app.models import User
from app.services import chat_service
from app.services.llm import LLMClient, estimate_tokens, get_llm_client

logger = logging.getLogger(__name__)
router = APIRouter(tags=["chat"])


def _sse(data: dict) -> str:
    """把一个 dict 包成一条 SSE 事件文本：`data: {json}\\n\\n`。

    两个换行是 SSE 协议规定的事件分隔符；ensure_ascii=False 保留中文原样。
    """
    return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"


# ---- 单轮 ----------------------------------------------------------------


@router.post("/chat", response_model=schemas.ChatOut)
async def chat(
    body: schemas.ChatIn,
    current_user: User = Depends(get_current_user),
    client: LLMClient = Depends(get_llm_client),
) -> schemas.ChatOut:
    """POST /api/v1/chat：单轮问答，成功 200 返回完整 ChatOut（不存历史）。

    需登录（401）。业务（调模型）在 chat_service.single_turn；
    client 经 Depends 注入，测试可替换为 FakeLLMClient，不打真实模型。
    """
    return await chat_service.single_turn(client, body.message, body.temperature)


@router.post("/chat/stream")
async def chat_stream(
    body: schemas.ChatIn,
    current_user: User = Depends(get_current_user),
    client: LLMClient = Depends(get_llm_client),
) -> StreamingResponse:
    """POST /api/v1/chat/stream：单轮流式问答，返回 SSE 流（text/event-stream）。

    需登录（401）。响应一旦开始就先发出 200 + SSE 响应头，此后无法再改状态码，
    所以生成器内部任何模型错误都只能以 `event: error` 写进事件流（见 gen 内 except）。
    前端在第 10 周才用 fetch + ReadableStream 接入，本接口先把后端打通。
    """

    async def gen() -> AsyncIterator[str]:
        """单轮流式 SSE 生成器：每 yield 一帧就向客户端推送；create() 一开始即提交 200 头。"""
        # 此时 HTTP 头尚未发出；但 create() 一旦开始，200 + SSE 头就提交了。
        messages = [{"role": "user", "content": body.message}]
        try:
            async for delta in client.stream_chat(
                messages,
                temperature=body.temperature if body.temperature is not None else 0.3,
            ):
                yield _sse({"delta": delta})
            yield "data: [DONE]\n\n"
        except Exception as exc:  # noqa: BLE001 流式错误只能进事件流，不能再改状态码
            code = exc.code if isinstance(exc, AppError) else "llm_error"
            message = exc.message if isinstance(exc, AppError) else str(exc)
            yield f"event: error\n{_sse({'code': code, 'message': message})}"

    return StreamingResponse(gen(), media_type="text/event-stream")


# ---- 结构化输出 -----------------------------------------------------------


@router.post("/chat/tags", response_model=schemas.DocumentTags)
async def document_tags(
    body: schemas.DocumentTagsRequest,
    current_user: User = Depends(get_current_user),
    client: LLMClient = Depends(get_llm_client),
) -> schemas.DocumentTags:
    """POST /api/v1/chat/tags：让模型把一段文本抽成结构化标签。

    需登录（401）。这里体现「同一个 Pydantic 模型锁两端」：入参 DocumentTagsRequest
    锁 HTTP 请求体，出参 DocumentTags 锁 LLM 返回（内部走 structured output，
    模型不按 schema 返回会校验失败/降级 JSON mode 重试，业务上由 client.structured 兜底）。
    """
    # 入参由 DocumentTagsRequest 锁（HTTP 入口），出参由 DocumentTags 锁（LLM 出口）
    result = await client.structured(body.content, schemas.DocumentTags)
    return result  # type: ignore[return-value]


# ---- 多轮对话资源 ----------------------------------------------------------

conv_router = APIRouter(prefix="/conversations", tags=["conversations"])


@conv_router.post(
    "",
    response_model=schemas.ConversationOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_conversation(
    body: schemas.ConversationCreateIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> schemas.ConversationOut:
    """POST /api/v1/conversations：新建一个属于当前用户的空对话，201 返回。

    标题可由前端给（如用首句提问），不给则用默认标题；user_id 只取自登录态，
    不信请求体，从源头杜绝把对话挂到别人名下。
    """
    convo = await crud.chat.create_conversation(db, current_user.id, body.title)
    return schemas.ConversationOut.model_validate(convo)


@conv_router.get("", response_model=schemas.Page[schemas.ConversationOut])
async def list_conversations(
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
    """GET /api/v1/conversations：分页列出「当前用户自己」的对话（不含别人的）。

    返回 Page 信封 {items,total,skip,limit}；隔离条件 user_id 在 crud 层拼进 WHERE。
    """
    items, total = await crud.chat.list_conversations_for_user(
        db, current_user.id, skip, limit
    )
    return {
        "items": [schemas.ConversationOut.model_validate(c) for c in items],
        "total": total,
        "skip": skip,
        "limit": limit,
    }


@conv_router.get(
    "/{conversation_id}/messages",
    response_model=list[schemas.MessageOut],
)
async def list_messages(
    conversation_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[schemas.MessageOut]:
    """GET /conversations/{id}/messages：按时间顺序取某对话的全部消息（气泡流数据源）。

    先做属主校验：对话不存在或不属于当前用户一律返 404（不返 403，避免泄露 id 是否存在）。
    """
    convo = await crud.chat.get_conversation_for_user(
        db, conversation_id, current_user.id
    )
    if convo is None:
        raise AppError("conversation_not_found", "对话不存在", 404)
    msgs = await crud.chat.list_messages(db, conversation_id)
    return [schemas.MessageOut.model_validate(m) for m in msgs]


@conv_router.post(
    "/{conversation_id}/messages",
    response_model=schemas.ConversationReplyOut,
)
async def reply_message(
    conversation_id: int,
    body: schemas.ConversationMessageIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    client: LLMClient = Depends(get_llm_client),
) -> schemas.ConversationReplyOut:
    """POST /conversations/{id}/messages：在某对话里发一条消息并拿到模型回复（非流式）。

    完整多轮链路在 chat_service.reply_in_conversation：校验属主→存 user 消息→
    取全量历史拼 system+历史→调模型→存 assistant 消息与 token usage，再一并返回。
    对话不属于当前用户返 404。模型本身无状态，「记得上文」完全靠这里回灌的库存历史。
    """
    user_msg, assistant_msg, result = await chat_service.reply_in_conversation(
        db,
        conversation_id,
        current_user.id,
        body.message,
        client,
        body.temperature,
    )
    return schemas.ConversationReplyOut(
        user_message=schemas.MessageOut.model_validate(user_msg),
        assistant_message=schemas.MessageOut.model_validate(assistant_msg),
        model=result.model,
        finish_reason=result.finish_reason,
    )


@conv_router.post("/{conversation_id}/stream")
async def conversation_stream(
    conversation_id: int,
    body: schemas.ConversationMessageIn,
    current_user: User = Depends(get_current_user),
    client: LLMClient = Depends(get_llm_client),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_session_factory),
) -> StreamingResponse:
    """POST /conversations/{id}/stream：多轮流式问答（边生成边推 SSE，结束后落库）。

    与非流式多轮的关键区别是**事务边界**：不能在一个请求级写事务里先 INSERT 用户消息、
    再长时间开着流（会一直占写锁，流后再写助手消息就撞锁）。所以这里先用「独立短事务」
    完成属主校验 + 存用户消息并提交，随后开 SSE 流；流正常结束后再开第二个短事务，
    把拼好的完整回答落库。流式期间模型报错同样只能进 `event: error`。

    W10 后半轮修掉 W5 遗留的两个债：
    1) 悬挂消息：开流前 INSERT 的 user 消息，如果流失败或客户端断连就永远没有
       配对的 assistant 回复，历史里留半截。这里用生成器的 finally 兜底删除它
       （前端有「重试」按钮），并用 shield 保证断连取消时清理任务不被一起取消。
    2) 消费 include_usage：把模型流末尾的 usage chunk 收进 usage_sink，
       落库时优先写真实 token，上游不给才退回 tiktoken 估算。
    """
    # 注意：不能在请求级共享会话（get_current_user 的 get_db）里先 INSERT 再开流，
    # 否则写事务会一直占着到流结束，流后再写助手消息就撞数据库写锁。
    # 这里用「独立短事务」完成属主校验+存用户消息，提交后再开 SSE 流。
    async with session_factory() as prep_db, prep_db.begin():
        convo, messages, _user_msg = await chat_service.prepare_stream_turn(
            prep_db, conversation_id, current_user.id, body.message
        )
    prompt_estimate = sum(estimate_tokens(m["content"]) for m in messages)
    temperature = body.temperature if body.temperature is not None else 0.3
    # 出参式收集真实 usage：生成器只能 yield 文本，收尾 chunk 的 usage 写进这里
    usage_sink: dict[str, int] = {}

    async def discard_dangling_turn() -> None:
        """删掉没有配到回答的那条 user 消息；清理失败只记日志，不影响前端。"""

        try:
            async with session_factory() as session, session.begin():
                await crud.chat.delete_message(session, convo.id, _user_msg.id)
        except Exception:  # noqa: BLE001 清理是 best-effort，不能再抛进已发出的流
            logger.exception("discard dangling stream turn failed: convo=%s", convo.id)

    async def gen() -> AsyncIterator[str]:
        """多轮流式 SSE 生成器：边收 delta 推送边累积到 chunks，结束后用完整回答落库。"""
        chunks: list[str] = []
        persisted = False
        try:
            async for delta in client.stream_chat(
                messages, temperature=temperature, usage_sink=usage_sink
            ):
                chunks.append(delta)
                yield _sse({"delta": delta})
            yield "data: [DONE]\n\n"
        except Exception as exc:  # noqa: BLE001 头已 200，错误只能进事件流
            code = exc.code if isinstance(exc, AppError) else "llm_error"
            message = exc.message if isinstance(exc, AppError) else str(exc)
            yield f"event: error\n{_sse({'code': code, 'message': message})}"
            return
        else:
            # 流正常结束后，再开一个独立短事务落库助手回答（含真实 usage）
            answer = "".join(chunks)
            async with session_factory() as session, session.begin():
                await chat_service.persist_stream_reply(
                    session, convo.id, answer, prompt_estimate, usage_sink or None
                )
            persisted = True
        finally:
            if not persisted:
                # CancelledError / GeneratorExit（用户点停止）会走这里。
                # shield 让清理任务不被「断连取消」顺带取消掉。
                cleanup = asyncio.create_task(discard_dangling_turn())
                try:
                    await asyncio.shield(cleanup)
                except asyncio.CancelledError:
                    try:
                        await cleanup
                    except asyncio.CancelledError:
                        pass

    return StreamingResponse(gen(), media_type="text/event-stream")
