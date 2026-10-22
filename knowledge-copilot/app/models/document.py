"""Document 模型（第 4 周建表，第 6 周加 RAG 索引状态）。"""

from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    String,
    Text,
    func,
)
from sqlalchemy import (
    Enum as SAEnum,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base
from app.models.enums import DocumentStatus


class Document(Base):
    __tablename__ = "documents"
    # 显式 CHECK：SQLAlchemy 的 non-native Enum 在 SQLite 上不会自动生成约束，
    # 手写一份保证 Postgres/SQLite 都在数据库层拒绝非法状态（不只靠 Python 枚举）。
    __table_args__ = (
        CheckConstraint(
            "status IN ('processing', 'ready', 'failed')",
            name="ck_documents_status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(500))
    content: Mapped[str] = mapped_column(Text, default="")
    # 外键列：必须建索引；ondelete=CASCADE 与 User 侧级联对应
    owner_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
    )
    # 第 6 周：RAG 离线索引状态。VARCHAR + CHECK（native_enum=False），
    # Postgres/SQLite 通用；旧行回填 ready（它们没有向量索引，但历史语义先放行）。
    status: Mapped[DocumentStatus] = mapped_column(
        SAEnum(
            DocumentStatus,
            native_enum=False,
            length=20,
            values_callable=lambda e: [m.value for m in e],
        ),
        server_default=DocumentStatus.PROCESSING.value,
        default=DocumentStatus.PROCESSING,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.current_timestamp()
    )

    owner: Mapped["User"] = relationship(back_populates="documents")  # noqa: F821
