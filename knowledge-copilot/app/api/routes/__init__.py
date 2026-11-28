"""路由聚合入口：把各业务模块的子路由器挂到同一个 /api/v1 前缀下。

分层位置：main.py 只 include 这里的总 router；每个业务一个文件（auth/documents/...），
新增接口时在本文件 include 一次即可，不必改动应用入口。
"""

from fastapi import APIRouter

from app.api.routes import (
    admin,
    agent,
    auth,
    chat,
    documents,
    echo,
    graph,
    health,
    rag,
    stream,
)

# 所有接口统一版本前缀，类似前端 axios 的 baseURL="/api/v1"
API_PREFIX = "/api/v1"
router = APIRouter(prefix=API_PREFIX)

# include_router = 把子模块声明的路径登记到总路由器；chat 模块有两组路由（单轮 + 多轮会话）。
# 注意：父 router 已带 prefix=/api/v1，include 时不要再传 prefix，否则路径会变成
# /api/v1/api/v1/... 导致 404；子路由前缀（/auth、/documents 等）在各自模块里定义。
router.include_router(health.router)
router.include_router(auth.router)
router.include_router(documents.router)
router.include_router(rag.router)
router.include_router(agent.router)
router.include_router(graph.router)
# W10 流式端点与 W9 非流式共用 /graph 前缀；注册顺序不影响匹配（路径不同）。
router.include_router(stream.router)
router.include_router(chat.router)
router.include_router(chat.conv_router)
router.include_router(admin.router)
router.include_router(echo.router)
