"""ORM 模型包（第 6 周从单文件 models.py 拆分）。

保持 `from app.models import User, Document, ...` 的导入路径不变，
全项目（路由/crud/services/alembic/tests）无需改动；新增模型在此注册即可
被 Base.metadata 与 Alembic autogenerate 看见。
"""

from app.models.base import Base
from app.models.chat import Conversation, Message
from app.models.document import Document
from app.models.enums import DocumentStatus
from app.models.user import User

__all__ = [
    "Base",
    "Conversation",
    "Document",
    "DocumentStatus",
    "Message",
    "User",
]
