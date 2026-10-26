"""示例接口（第 1 周）：演示 Pydantic 零信任入参校验 + Depends 注入。

  POST /api/v1/echo   请求体 EchoIn，原样重复后返回 EchoOut
  GET  /api/v1/hello  无参演示，返回 HelloOut

路由层职责：只做「收参 -> 处理 -> 用 response_model 约束出参」，
不写业务。response_model 类似给返回值套上 TS 接口/Pick：多给的字段会被丢掉。
"""

from fastapi import APIRouter, Depends

from app.api.deps import get_request_id
from app.schemas import EchoIn, EchoOut, HelloOut

# tags=["echo"] 只影响 /docs 里的分组显示，不改变路径
router = APIRouter(tags=["echo"])


@router.post("/echo", response_model=EchoOut)
async def echo(body: EchoIn, request_id: str = Depends(get_request_id)) -> EchoOut:
    """POST /api/v1/echo：把 body.message 重复 body.times 次返回。

    请求体：EchoIn（message 非空、times 在允许区间，字段类型固定）。
    成功 200 返回 EchoOut；字段缺失/越界/类型错由 Pydantic 自动拦成 422，
    不需要自己写 if 校验——这就是「零信任入参」：入口先证伪再进函数。
    """
    # 非法入参（空 message / times 越界 / 类型错）由 FastAPI+Pydantic 自动返回 422
    return EchoOut(reply=body.message * body.times, request_id=request_id)


@router.get("/hello", response_model=HelloOut)
async def hello(request_id: str = Depends(get_request_id)) -> HelloOut:
    """GET /api/v1/hello：无查询参数的最小演示，成功 200 返回 HelloOut。"""
    return HelloOut(say="hello", request_id=request_id)
