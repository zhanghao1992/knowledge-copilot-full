"""数据访问层（repository）：只做数据库操作，不懂 HTTP。

显式导入子模块，使 `crud.user.xxx` / `crud.document.xxx` / `crud.chat.xxx` 可用。
"""

from app.crud import chat, document, user

__all__ = ["user", "document", "chat"]
