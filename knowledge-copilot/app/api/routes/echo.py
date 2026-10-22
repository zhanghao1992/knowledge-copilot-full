"""示例接口：演示 Pydantic 零信任入参校验 + Depends 注入。"""

from fastapi import APIRouter, Depends

from app.api.deps import get_request_id
from app.schemas import EchoIn, EchoOut, HelloOut

router = APIRouter(tags=["echo"])


@router.post("/echo", response_model=EchoOut)
async def echo(body: EchoIn, request_id: str = Depends(get_request_id)) -> EchoOut:
    # 非法入参（空 message / times 越界 / 类型错）由 FastAPI+Pydantic 自动返回 422
    return EchoOut(reply=body.message * body.times, request_id=request_id)


@router.get("/hello", response_model=HelloOut)
async def hello(request_id: str = Depends(get_request_id)) -> HelloOut:
    return HelloOut(say="hello", request_id=request_id)
