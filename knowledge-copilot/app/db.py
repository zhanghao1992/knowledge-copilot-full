"""数据库引擎与会话生命周期（第 4 周最关键的一块）。

- engine：全局单例，管理连接池，应用启动建一次（lifespan 里 dispose）。
- session：一次请求 / 一个工作单元，封装事务和已读对象。
  session 不是并发安全的，绝不能全局共享，必须每请求新建（Depends 注入）。
- get_db 用 session.begin() 包一层：路由正常返回自动 commit，抛异常自动 rollback。

前端类比：engine 像一个全局共享的连接池/HTTP agent；session 像每个请求
自己的事务上下文，类似 Redux 每次 dispatch 的一段原子更新。
"""

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import settings

# SQLite（测试/本地文件）需要 check_same_thread=False；postgres 驱动忽略此参数
connect_args = (
    {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}
)

engine = create_async_engine(
    settings.database_url,
    pool_pre_ping=True,  # 取连接前先探活，避免拿到数据库重启后的死连接
    echo=False,  # 排查 N+1 时临时改 True，可看到实际发出的 SQL
    connect_args=connect_args,
)

# 会话工厂：本身不是 session，调用它（SessionLocal()）才产出一个新会话。
# expire_on_commit=False：提交后对象属性仍可直接读取；默认值 True 会在 commit 后
# 把对象标记为过期，之后访问属性要再发一次 SELECT（异步代码里甚至会触发懒加载报错）。
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def get_db() -> AsyncIterator[AsyncSession]:
    """FastAPI 依赖：给每个请求提供一个独立 session（路由里写 db: AsyncSession = Depends(get_db)）。

    前端类比：像 React Context 按请求注入资源，路由不用关心 session 怎么建、何时关；
    也像 axios 请求拦截器里新建的请求级配置，请求结束即回收，天然不会串请求。

    路由里通常只 flush（发 SQL 拿自增 id），不自己 commit；
    离开上下文时由这里统一提交，出错统一回滚。
    """
    async with SessionLocal() as session:
        # begin 上下文包住 yield：路由正常返回 → 退出时自动 commit；
        # 路由抛异常 → 自动 rollback 后异常继续向上抛给全局异常处理器
        async with session.begin():
            yield session


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """返回会话工厂。

    流式接口要在「请求级事务提交之后」用独立短事务落库助手回答，
    不能复用 get_db 的会话；做成依赖是为了测试能覆盖成 SQLite 工厂。
    """

    return SessionLocal
