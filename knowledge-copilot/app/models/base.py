"""ORM 声明基类：所有模型继承同一个 Base，Alembic 的 target_metadata 取 Base.metadata。"""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass
