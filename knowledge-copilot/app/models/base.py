"""ORM 声明基类：所有模型继承同一个 Base，Alembic 的 target_metadata 取 Base.metadata。

分层位置：models 层最底层，user/document/chat 等表模型都继承这里的 Base。
为什么必须共用一个 Base：它内部持有一份 metadata（表结构注册表），
所有继承它的类都会把自己对应的表登记进去；建表、Alembic 自动生成迁移脚本时，
扫描的正是这一份 metadata。

前端类比：声明一个模型类 ≈ 写一个 TypeScript interface 描述数据形状；
区别是 ORM 类不只是类型，还带「类 ↔ 数据表」的运行时映射，能直接拿来查库。
"""

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """全部 ORM 模型的统一父类（自身不对应任何表）。

    DeclarativeBase 提供「声明式」写法：子类里用 mapped_column 声明字段，
    SQLAlchemy 据此推导出表名、列类型和关系，并登记进 Base.metadata。
    """

    pass
