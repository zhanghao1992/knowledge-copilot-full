"""LLM 对话接口（第 5 周），全部受登录保护。

  POST /api/v1/chat                     单轮对话（不落库）
  POST /api/v1/chat/stream              单轮流式（SSE，先打通，周 10 前端接）
  POST /api/v1/chat/tags                结构化输出：摘要+标签+分类
  POST /api/v1/conversations            新建对话 -> 201
  GET  /api/v1/conversations            我的对话列表（分页）
  POST /api/v1/conversations/{id}/messages   在某对话里发消息（多轮，落库）
  GET  /api/v1/conversations/{id}/messages   看某对话的全部消息
  POST /api/v1/conversations/{id}/stream     多轮流式（SSE）

属主隔离与会话校验同第 4 周：访问别人的 conversation 一律 404。
"""

import json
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

router = APIRouter(tags=["chat"])


def _sse(data: dict) -> str:
    return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"


# ---- 单轮 ----------------------------------------------------------------


@router.post("/chat", response_model=schemas.ChatOut)
async def chat(
    body: schemas.ChatIn,
    current_user: User = Depends(get_current_user),
    client: LLMClient = Depends(get_llm_client),
) -> schemas.ChatOut:
    return await chat_service.single_turn(client, body.message, body.temperature)


@router.post("/chat/stream")
async def chat_stream(
    body: schemas.ChatIn,
    current_user: User = Depends(get_current_user),
    client: LLMClient = Depends(get_llm_client),
) -> StreamingResponse:
    async def gen() -> AsyncIterator[str]:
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
    convo = await crud.chat.create_conversation(db, current_user.id, body.title)
    return schemas.ConversationOut.model_validate(convo)


@conv_router.get("", response_model=schemas.Page[schemas.ConversationOut])
async def list_conversations(
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> dict:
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
    # 注意：不能在请求级共享会话（get_current_user 的 get_db）里先 INSERT 再开流，
    # 否则写事务会一直占着到流结束，流后再写助手消息就撞数据库写锁。
    # 这里用「独立短事务」完成属主校验+存用户消息，提交后再开 SSE 流。
    async with session_factory() as prep_db, prep_db.begin():
        convo, messages, _user_msg = await chat_service.prepare_stream_turn(
            prep_db, conversation_id, current_user.id, body.message
        )
    prompt_estimate = sum(estimate_tokens(m["content"]) for m in messages)
    temperature = body.temperature if body.temperature is not None else 0.3

    async def gen() -> AsyncIterator[str]:
        chunks: list[str] = []
        try:
            async for delta in client.stream_chat(messages, temperature=temperature):
                chunks.append(delta)
                yield _sse({"delta": delta})
            yield "data: [DONE]\n\n"
        except Exception as exc:  # noqa: BLE001 头已 200，错误只能进事件流
            code = exc.code if isinstance(exc, AppError) else "llm_error"
            message = exc.message if isinstance(exc, AppError) else str(exc)
            yield f"event: error\n{_sse({'code': code, 'message': message})}"
            return
        # 流正常结束后，再开一个独立短事务落库助手回答
        answer = "".join(chunks)
        async with session_factory() as session, session.begin():
            await chat_service.persist_stream_reply(
                session, convo.id, answer, prompt_estimate
            )

    return StreamingResponse(gen(), media_type="text/event-stream")
