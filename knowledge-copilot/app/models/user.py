"""User 模型（第 4 周）：对应 users 表，账号、凭证与角色的唯一来源。

分层位置：models 层；被 crud/user.py 查询、被 schemas.UserOut 序列化、
被 core/security.py 的 JWT 用 id 引用。
"""

from datetime import datetime

from sqlalchemy import DateTime, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class User(Base):
    """用户表：一个注册账号一行，登录凭证与 RBAC 角色都在这里。"""

    __tablename__ = "users"

    # 主键：自增整数，由数据库生成（同时自带索引）
    id: Mapped[int] = mapped_column(primary_key=True)
    # 登录邮箱：唯一 + 索引（登录要按它查，唯一约束也在数据库层兜底）
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    # 展示名，String(100) 在数据库层限制最长 100 字符
    name: Mapped[str] = mapped_column(String(100))
    # 只存 argon2 哈希，绝不存明文（见 core/security.py）
    hashed_password: Mapped[str] = mapped_column(String(255))
    # 简单 RBAC：普通用户 / 管理员。
    # server_default 是「数据库层默认值」（建表 DDL 里的 DEFAULT，绕过 ORM 插入也生效）；
    # 普通 default 只是「Python 层默认值」（ORM 生成 INSERT 时填上）。两者一起写最稳妥。
    role: Mapped[str] = mapped_column(String(20), server_default="user", default="user")
    # 带时区的创建时间，默认值由数据库当前时间戳生成，不依赖应用服务器时钟
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.current_timestamp()
    )

    # 一对多导航；cascade + delete-orphan 对应外键的 ON DELETE CASCADE：
    # 删掉用户时，他名下文档一并删除
    documents: Mapped[list["Document"]] = relationship(  # noqa: F821
        back_populates="owner",
        cascade="all, delete-orphan",
    )
