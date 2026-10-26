"""统一业务错误。

路由/服务层里直接 raise AppError(...)，由 main.py 里注册的全局处理器
转成统一的 {"error": {"code": ..., "message": ...}} 响应（对应 NestJS 的 ExceptionFilter）。

为什么集中定义：各层只管「抛什么错」，不必关心 HTTP 状态码和响应 JSON 怎么拼，
错误响应格式全局一致，前端只需写一套错误解包逻辑。
"""


class AppError(Exception):
    """可预期的业务异常基类（参数非法、未登录、越权、资源不存在等）。

    参数：
        code: 机器可读的错误码（如 token_expired），前端按它分支处理。
        message: 给人看的中文提示，可直接展示。
        status_code: 对应的 HTTP 状态码，默认 400。
    """

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        self.code = code
        self.message = message
        self.status_code = status_code
        super().__init__(message)
