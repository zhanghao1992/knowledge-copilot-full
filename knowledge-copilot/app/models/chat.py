"""Conversation / Message 模型（第 5 周）。模型本身无状态，记忆靠 messages 表。"""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class Conversation(Base):
    """一次多轮对话，属于某个用户。"""

    __tablename__ = "conversations"

    # 自增主键
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200), default="新对话")
    # 属主外键，同样 CASCADE + 索引：删用户时连会话带消息一起清掉
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
    )
    # 带时区时间戳，数据库层生成默认值
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.current_timestamp()
    )

    # 一对多：一个会话下的消息按 id 升序（即时间顺序）；
    # delete-orphan 表示消息脱离会话（会话被删）时一并删除
    messages: Mapped[list["Message"]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="Message.id",
    )


class Message(Base):
    """对话中的一条消息：role 只能是 user / assistant（system 不入库，由服务层注入）。"""

    __tablename__ = "messages"

    # 自增主键
    id: Mapped[int] = mapped_column(primary_key=True)
    # 所属会话外键，CASCADE：会话删除时消息随之删除；索引加速按会话拉历史
    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"),
        index=True,
    )
    # 发言方：user / assistant（数据库层未加 CHECK，合法值由服务层写入时保证）
    role: Mapped[str] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text)
    # 只有 assistant 消息有模型用量；user 消息这两列为 NULL。为周 11 成本看板留数据
    prompt_tokens: Mapped[int | None] = mapped_column(nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(nullable=True)
    # 带时区时间戳，数据库层生成默认值
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.current_timestamp()
    )

    # 多对一反向导航；与 Conversation.messages 用 back_populates 成对声明，
    # 两边在内存中互相同步（给会话 append 消息时，消息的 conversation 自动指向它）
    conversation: Mapped["Conversation"] = relationship(back_populates="messages")
