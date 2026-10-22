"""User 模型（第 4 周）。"""

from datetime import datetime

from sqlalchemy import DateTime, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    # 登录邮箱：唯一 + 索引（登录要按它查，唯一约束也在数据库层兜底）
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(100))
    # 只存 argon2 哈希，绝不存明文（见 core/security.py）
    hashed_password: Mapped[str] = mapped_column(String(255))
    # 简单 RBAC：普通用户 / 管理员。默认值在数据库层生成，两库通用
    role: Mapped[str] = mapped_column(String(20), server_default="user", default="user")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.current_timestamp()
    )

    # 一对多导航；cascade + delete-orphan 对应外键的 ON DELETE CASCADE：
    # 删掉用户时，他名下文档一并删除
    documents: Mapped[list["Document"]] = relationship(  # noqa: F821
        back_populates="owner",
        cascade="all, delete-orphan",
    )
