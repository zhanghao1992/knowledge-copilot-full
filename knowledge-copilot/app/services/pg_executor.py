"""第 12 周：pgvector 的真实同步 SQL 执行器（W11 骨架的最后一块）。

分层位置：services 层的基础设施适配（≈ 前端常写的「后端响应 → 组件数据」
adapter），只负责「拿连接、执行 SQL、把行转成 dict」，不含任何检索业务语义——
SQL 长什么样、为什么先 DELETE 再 INSERT、owner_id 过滤写在哪，全部仍在
`pgvector_store.py`，本文件换驱动也不用改那边一行。

为什么用 SQLAlchemy 同步引擎 + psycopg3，而不是裸 psycopg：
- W11 的离线测试把 SQL 写成了 `:name` 命名占位符（SQLAlchemy text 风格），
  裸 psycopg3 用的是 `%(name)s`。走 `create_engine("postgresql+psycopg://…")`
  + `text(sql)`，:name 占位符、executemany（params 传 list[dict]）全部原生支持，
  PgVectorStore 里已被 11 个离线测试钉住的 SQL 一个字符都不用动；
- 连接池、pre_ping、事务边界直接白拿，不必自己管 connection 生命周期。

事件循环权衡（刻意保持同步）：VectorStore Protocol 三个方法都是同步的，
Chroma 客户端同样是同步库，今天 `rag_service` / `ingest_service` 本来就直接
在 async 函数里调同步检索（Chroma 本地磁盘 IO 也会占住线程）。因此 pgvector
执行器先保持与 Chroma 完全同构，不在这里偷偷改 async 签名制造两套行为；
「全部 to_thread 化」对两条向量链路是同一项优化，已登记为技术债，届时一起改。

为什么读的是 async 连接串却换驱动：`APP_DATABASE_URL` 是
`postgresql+asyncpg://…` 给应用的 async engine 用；同步执行器把方言段替换成
`postgresql+psycopg://`，指向同一个库、同一套凭据，只是连接通道不同。
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from app.core.config import settings


def sync_database_url() -> str:
    """把应用的 async DSN 翻译成 psycopg3 同步 DSN。

    `postgresql+asyncpg://` → `postgresql+psycopg://`；其余（用户/口令/主机/库名）
    原样保留。配置成 SQLite（离线测试库）时直接拒绝：pgvector 类型和 `<=>` 操作符
    只存在于装了扩展的 PostgreSQL，静默拿 SQLite 去跑只会得到不知所云的语法错误。
    """

    url = settings.database_url
    if not url.startswith("postgresql+"):
        raise RuntimeError(
            f"pgvector 只能接 PostgreSQL，当前数据库驱动是 {url.split(':', 1)[0]}；"
            "检查 APP_DATABASE_URL 是否指向 pgvector/pgvector:pg18 容器"
        )
    return url.replace("postgresql+asyncpg://", "postgresql+psycopg://", 1)


# 进程级单例引擎：连接池是有状态资源，不能每次检索都 create_engine
# （会建一堆 TCP 连接又不关，压测时直接把库的连接数打满）。lru_cache 与
# vector_store.get_vector_store 的单例模式同一思路。
@lru_cache(maxsize=1)
def shared_engine() -> Engine:
    """返回（首次调用时创建）pgvector 同步引擎，连接池全进程共享。"""

    return create_engine(
        sync_database_url(),
        pool_pre_ping=True,   # 容器重启后池里的死连接先探活，避免首请求 502
        pool_size=5,
        max_overflow=5,
        future=True,
    )


class PsycopgSqlExecutor:
    """真实 PostgreSQL 执行器，满足 `pgvector_store.SqlExecutor` Protocol。

    params 约定与 W11 假执行器一致：
    - None / dict：执行单条，SELECT 返回 `list[dict]`，写操作返回 []；
    - list[dict]：executemany 批量执行（搬迁灌块用），返回 []。

    事务：每次 execute 独立事务（with engine.begin()），成功提交、异常回滚。
    upsert 的「先 DELETE 后批量 INSERT」因此必须在同一次 execute 里完成才能原子——
    PgVectorStore 现状是两次 execute（先删、后插），中间崩溃理论上会丢该文档的
    向量索引；但后台任务失败会把文档置 failed 并可一键重建索引（W10 状态机），
    以可重试性换实现简单，这里不点假原子。
    """

    def __init__(self, engine: Engine | None = None) -> None:
        # 允许注入引擎：测试可以给假引擎，脚本可以给共享引擎。
        self._engine = engine or shared_engine()

    def execute(
        self, sql: str, params: dict[str, Any] | list[dict[str, Any]] | None = None
    ) -> list[dict[str, Any]]:
        stmt = text(sql)
        with self._engine.begin() as conn:
            if isinstance(params, list):
                # executemany：psycopg3 走批量协议，比逐条 round-trip 快一个量级。
                conn.execute(stmt, params)
                return []
            result = conn.execute(stmt, params or {})
            if not result.returns_rows:
                return []
            # mapping().all() 把 Row 转成普通 dict，PgVectorStore 才能用 row["doc_id"]
            # 这种与假执行器完全一致的取值方式。
            return [dict(row) for row in result.mappings().all()]
