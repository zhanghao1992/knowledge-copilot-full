"""conversations / messages 表的数据访问（第 5 周）。

延续第 4 周的属主隔离约定：
- 单个会话的所有读写都先经过 get_for_user(id, user_id)，查不到和「别人的」
  在调用方看来没有区别，统一按 404 处理（防会话 id 枚举）。
"""

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import models


async def create_conversation(
    db: AsyncSession,
    user_id: int,
    title: str | None = None,
) -> models.Conversation:
    """新建一个属于 user_id 的空对话（标题缺省「新对话」）。只 flush，事务统一提交。"""
    convo = models.Conversation(user_id=user_id, title=title or "新对话")
    db.add(convo)
    await db.flush()
    return convo


async def list_conversations_for_user(
    db: AsyncSession, user_id: int, skip: int, limit: int
) -> tuple[list[models.Conversation], int]:
    """分页取该用户的对话（按 id 倒序，新的在前），同时返回对话总数用于分页信封。"""
    stmt = (
        select(models.Conversation)
        .where(models.Conversation.user_id == user_id)
        .order_by(models.Conversation.id.desc())
        .offset(skip)
        .limit(limit)
    )
    items = list((await db.execute(stmt)).scalars().all())
    total = (
        await db.execute(
            select(func.count())
            .select_from(models.Conversation)
            .where(models.Conversation.user_id == user_id)
        )
    ).scalar_one()
    return items, total


async def get_conversation_for_user(
    db: AsyncSession, conversation_id: int, user_id: int
) -> models.Conversation | None:
    """WHERE id=? AND user_id=?：属主不匹配与不存在不可区分（配合 404）。"""

    return (
        await db.execute(
            select(models.Conversation).where(
                models.Conversation.id == conversation_id,
                models.Conversation.user_id == user_id,
            )
        )
    ).scalar_one_or_none()


async def add_message(
    db: AsyncSession,
    conversation_id: int,
    role: str,
    content: str,
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
) -> models.Message:
    """往会话追加一条消息（role 为 user/assistant/system），可选记录该轮 token 用量。

    prompt/completion tokens 落库是为周 11 的成本看板攒数据；refresh 取回自增 id 与 created_at。
    """
    msg = models.Message(
        conversation_id=conversation_id,
        role=role,
        content=content,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
    )
    db.add(msg)
    await db.flush()
    await db.refresh(msg)  # 拿到 id / created_at
    return msg


async def delete_message(
    db: AsyncSession, conversation_id: int, message_id: int
) -> bool:
    """删掉一条刚插入但没等到回答的消息（流式失败/断连的悬挂消息清理）。

    WHERE 同时带 conversation_id 与 message_id：即便调用方拿到了错误的 id，
    也不会误删别的会话里的消息。属主校验在流式开流前已完成（会话 id 来自
    get_conversation_for_user），这里不需要再查一遍用户表。
    """

    result = await db.execute(
        delete(models.Message).where(
            models.Message.id == message_id,
            models.Message.conversation_id == conversation_id,
        )
    )
    return result.rowcount > 0


async def list_messages(
    db: AsyncSession, conversation_id: int
) -> list[models.Message]:
    """按发生顺序取出会话内全部消息（本周对话短，先全量拼；周 11 做滑窗+摘要）。"""

    return list(
        (
            await db.execute(
                select(models.Message)
                .where(models.Message.conversation_id == conversation_id)
                .order_by(models.Message.id)
            )
        )
        .scalars()
        .all()
    )
