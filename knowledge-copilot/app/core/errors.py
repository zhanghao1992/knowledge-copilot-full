"""统一业务错误。

路由/服务层里直接 raise AppError(...)，由 main.py 里注册的全局处理器
转成统一的 {"error": {"code": ..., "message": ...}} 响应（对应 NestJS 的 ExceptionFilter）。
"""


class AppError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        self.code = code
        self.message = message
        self.status_code = status_code
        super().__init__(message)
