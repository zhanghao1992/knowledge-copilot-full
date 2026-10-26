"""Document 模型（第 4 周建表，第 6 周加 RAG 索引状态）：对应 documents 表。

分层位置：models 层；crud/document.py 负责查它，services/ingest_service.py
在上传后维护 status，并由 RAG 管线按 status 决定能否检索。
属主隔离的根基是 owner_id 外键——服务端只从 JWT 取当前用户，绝不信任请求体。
"""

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
    """用户上传的一篇文档：归属于某个 User，正文参与后续 RAG 切分与向量化。"""

    __tablename__ = "documents"
    # 显式 CHECK：SQLAlchemy 的 non-native Enum 在 SQLite 上不会自动生成约束，
    # 手写一份保证 Postgres/SQLite 都在数据库层拒绝非法状态（不只靠 Python 枚举）。
    __table_args__ = (
        CheckConstraint(
            "status IN ('processing', 'ready', 'failed')",
            name="ck_documents_status",
        ),
    )

    # 自增主键
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(500))
    # Text 不限制长度，适合长正文；Python 层默认空串（老数据迁移友好）
    content: Mapped[str] = mapped_column(Text, default="")
    # 外键列：必须建索引；ondelete="CASCADE" 是数据库层级联——
    # users 行被删时数据库自动删掉其名下文档，不依赖应用是否在线。
    # index=True 加速「查某用户的全部文档」和级联删除时的反查定位。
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
