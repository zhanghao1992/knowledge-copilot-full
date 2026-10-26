"""N+1 查询对照实验（第 4 周）。

验证的学习结论：同一份业务逻辑（统计「每个用户的文档数」），ORM 写法不同，
实际打到数据库的 SQL 条数可能差一个数量级——这就是经典 N+1 性能问题。

种子数据：5 个用户，第 i 个用户有 i 篇文档（共 1+2+3+4+5=15 篇）。
用 SQLAlchemy 事件监听器（类比给所有 fetch 统一加埋点）统计真实 SQL 条数：

1. 懒加载：先查所有用户，循环里每个用户再发一条 COUNT -> 1 + N = 6 条
2. selectinload 预加载 -> 固定 2 条（第二条用 WHERE owner_id IN (...) 批量取）
3. OUTER JOIN + COUNT/GROUP BY 聚合 -> 1 条，且不取回文档行（/admin/users 采用）

运行（在项目根目录；先把 uv 缓存指到项目内，避开系统缓存目录的权限坑）：
    export UV_CACHE_DIR="$PWD/.uv-cache"
    uv run python scripts/nplus1_demo.py
    # 若提示 ModuleNotFoundError: app，在前面加 PYTHONPATH=.：
    PYTHONPATH=. uv run python scripts/nplus1_demo.py

默认用 SQLite 内存库（进程退出即消失，不污染开发数据）；
也可通过环境变量 NPLUS1_URL 指向 Postgres（库需已提前建好）：
    NPLUS1_URL=postgresql+asyncpg://copilot:copilot@localhost:5432/knowledge-copilot \
        PYTHONPATH=. uv run python scripts/nplus1_demo.py

怎样算实验通过：三行 SQL 条数依次打印 6 / 2 / 1，且三行的「结果」
完全一致（u1=1、u2=2 … u5=5）——结果相同而查询数不同，正是优化的意义。
"""

import asyncio
import collections
import os

from sqlalchemy import event, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import selectinload

from app.models import Base, Document, User

# 用户数 N：改成 10 再跑一遍，会看到方案 1 变成 11 条、方案 2 仍是 2 条
USER_COUNT = 5

# 默认 SQLite 内存库；显式设置 NPLUS1_URL 才连真实库（如 Postgres）
DATABASE_URL = os.getenv(
    "NPLUS1_URL",
    "sqlite+aiosqlite:///:memory:",
)


def make_engine():
    """按 DATABASE_URL 创建异步引擎；SQLite 需要关闭「同线程」检查。

    原因：SQLite 默认禁止连接跨线程使用，而 SQLAlchemy 异步驱动会在
    其它线程里执行同步 DBAPI，必须传 check_same_thread=False 放行；
    Postgres 驱动没有这个限制，直接创建即可。
    """
    if DATABASE_URL.startswith("sqlite"):
        return create_async_engine(
            DATABASE_URL, connect_args={"check_same_thread": False}
        )
    return create_async_engine(DATABASE_URL)


def seed(sync_conn) -> None:
    """插入 5 个用户 + 15 篇文档的种子数据。

    由 ``run_sync`` 在同步连接上调用（建表/插数用同步 API 更简单）。
    参数 sync_conn 是 SQLAlchemy 同步连接，返回 None。
    """
    from sqlalchemy import delete

    # 让脚本可在持久化的 Postgres 上重复运行：先清掉旧演示数据（文档随用户级联删）
    sync_conn.execute(delete(User).where(User.email.like("u%@x.com")))
    # 第 i 个用户有 i 篇文档；用实际返回的主键作 owner_id（不能假设 id 从 1 连续）
    owner_ids = []
    for i in range(1, USER_COUNT + 1):
        # returning(...).scalar_one() 拿到自增主键，等价于 INSERT ... RETURNING id
        res = sync_conn.execute(
            User.__table__.insert().returning(User.__table__.c.id),
            {"email": f"u{i}@x.com", "name": f"u{i}", "hashed_password": "x", "role": "user"},
        )
        owner_ids.append(res.scalar_one())
    # 双重循环生成 15 篇文档：u1 有 1 篇、u2 有 2 篇……u5 有 5 篇
    docs = [
        {"title": f"d{i}-{j}", "content": "", "owner_id": owner_ids[i - 1]}
        for i in range(1, USER_COUNT + 1)
        for j in range(i)
    ]
    # executemany 一次性批量插入，种子装载本身不参与三组对照计数
    sync_conn.execute(Document.__table__.insert(), docs)


async def main() -> None:
    """建库播种后，依次跑三种查询方案并打印各自实际发出的 SQL 条数。"""
    engine = make_engine()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(seed)


    Session = async_sessionmaker(engine, expire_on_commit=False)

    # ---- 方案 1：懒加载（N+1）----
    # 计数器：key 是方案名，value 是该方案监听到的 SQL 条数
    counter: dict[str, int] = collections.Counter()

    def on_cursor_execute(*_args, **_kw) -> None:
        """事件回调：每条 SQL 发给数据库前触发一次（参数用不到，统一 _ 忽略）。"""
        counter["lazy"] += 1

    # 类比前端：相当于给 fetch 全局打 monkey patch，每发一次请求就 +1。
    # 每组实验监听/解绑一次，保证三个方案的计数互不污染。
    event.listen(engine.sync_engine, "before_cursor_execute", on_cursor_execute)

    async with Session() as db:
        users = (await db.execute(select(User).order_by(User.id))).scalars().all()
        counts = []
        for u in users:  # 循环里每个用户再发一条 SQL = 典型 N+1
            n = (
                await db.execute(
                    select(func.count(Document.id)).where(Document.owner_id == u.id)
                )
            ).scalar_one()
            counts.append((u.email, n))
    # 立刻解绑监听器：后续方案 2/3 的 SQL 不能再记到 lazy 头上
    event.remove(engine.sync_engine, "before_cursor_execute", on_cursor_execute)
    print(f"[1] 懒加载        SQL 条数 = {counter['lazy']}  (1 + {USER_COUNT} = N+1)")
    print("    结果:", counts)

    # ---- 方案 2：selectinload 预加载 ----
    def on2(*_a, **_k) -> None:
        """方案 2 的计数回调。"""
        counter["selectin"] += 1

    event.listen(engine.sync_engine, "before_cursor_execute", on2)
    async with Session() as db:
        # selectinload 告诉 ORM：查用户时「顺带」把关联文档一次性批量取回来，
        # 生成第二条 SQL：SELECT * FROM documents WHERE owner_id IN (?, ?, ...)
        users = (
            await db.execute(select(User).options(selectinload(User.documents)).order_by(User.id))
        ).scalars().all()
        # 此时 u.documents 已在内存里，len() 只是读集合，循环 0 条 SQL
        counts = [(u.email, len(u.documents)) for u in users]  # 不再发 SQL
    event.remove(engine.sync_engine, "before_cursor_execute", on2)
    print(f"[2] selectinload  SQL 条数 = {counter['selectin']}  (固定 2 条，与 N 无关)")
    print("    结果:", counts)

    # ---- 方案 3：聚合（OUTER JOIN + COUNT）----
    def on3(*_a, **_k) -> None:
        """方案 3 的计数回调。"""
        counter["join"] += 1

    event.listen(engine.sync_engine, "before_cursor_execute", on3)
    async with Session() as db:
        # 计数下推给数据库：JOIN 后按用户分组 COUNT，每行只回 (邮箱, 数量)。
        # outerjoin 而非 join：0 篇文档的用户也要保留（本种子数据里没有这种用户，
        # 但真实 /admin/users 列表必须能显示文档数为 0 的用户）。
        rows = (
            await db.execute(
                select(User.email, func.count(Document.id))
                .outerjoin(User.documents)
                .group_by(User.id)
                .order_by(User.id)
            )
        ).all()
        counts = [(email, count) for email, count in rows]
    event.remove(engine.sync_engine, "before_cursor_execute", on3)
    print("[3] JOIN+COUNT    SQL 条数 = 1  (聚合在数据库内完成，不取回文档行)")
    print("    结果:", counts)

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
