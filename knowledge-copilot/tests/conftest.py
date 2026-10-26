"""pytest 公共夹具。

第 4 周起用 SQLite 跑测试：每个用例一个独立的临时数据库文件 + 建表，
通过依赖覆盖把路由的 get_db 指向它。生产 / 本地开发仍走 Postgres。
用文件库（而非纯内存）是为了让需要直接读写库的测试（如提升 admin）
能从独立引擎/事件循环连到同一份数据。
"""

from collections.abc import AsyncIterator, Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.deps import get_db
from app.db import get_session_factory
from app.main import app
from app.models import Base
from app.services.embedding import (
    FakeEmbeddingClient,
    override_embedding_client,
)
from app.services.keyword_index import (
    InMemoryKeywordIndex,
    override_keyword_index,
)
from app.services.llm import get_llm_client
from app.services.vector_store import InMemoryVectorStore, override_vector_store
from tests.fakes import FakeLLMClient


@pytest.fixture
def client(tmp_path) -> Iterator[TestClient]:
    # tmp_path 是 pytest 内置夹具：每个用例独享一个临时目录（用完自动删）。
    # 前端类比：fixture ≈ Vitest/Jest 的 beforeEach + 一份全新 mock 数据，
    # 用例之间互不可见、可重复跑，绝不污染开发库（生产是 Postgres，这里换 SQLite）。
    db_path = tmp_path / "test.db"
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{db_path}",
        connect_args={"check_same_thread": False, "timeout": 10},
    )

    # WAL：流式接口要在「请求级只读事务仍开着」期间用另一个短事务写助手消息，
    # SQLite 默认 rollback journal 下读事务会阻塞写提交，WAL 允许读写并发。
    from sqlalchemy import event

    @event.listens_for(engine.sync_engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _record):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=5000")
        # SQLite 默认不强制外键！不开这个，ON DELETE CASCADE / 外键约束在单测里
        # 根本不会执行——测试会「绿得没意义」。必须逐连接打开（pragma 是连接级的）。
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()
    TestSession = async_sessionmaker(engine, expire_on_commit=False)

    async def _override_get_db() -> AsyncIterator[AsyncSession]:
        # 幂等建表；每用例独立文件，天然隔离
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with TestSession() as session:
            async with session.begin():
                yield session

    # dependency_overrides 是 FastAPI 官方的替换机制：路由声明 Depends(get_db)，
    # 这里把 get_db 这个「依赖」换成连临时库的版本，路由代码一行都不用改。
    # 前端类比 ≈ MSW 拦截接口换假响应；区别是这里在进程内直接换掉依赖函数，无 HTTP。
    app.dependency_overrides[get_db] = _override_get_db
    # 流式接口落库用的短事务工厂，也指向同一套测试库
    app.dependency_overrides[get_session_factory] = lambda: TestSession

    # 第 6 周：embedding 用确定性假向量、向量库用内存替身——
    # 测试绝不加载 torch/本地模型，也不碰 Chroma 磁盘目录。
    # 第 7 周：假 hash 向量的余弦距离分布比真实 bge 宽（相关问题也可能 0.5+），
    # 相关性门槛按真实模型校准（0.40），测试里放宽，门槛本身的行为另有单测覆盖。
    from app.core import config as config_module

    config_module.settings.vector_max_distance = 0.95
    config_module.settings.keyword_min_score = 0.0
    fake_embedder = FakeEmbeddingClient()
    fake_store = InMemoryVectorStore()
    # 第 7 周：BM25 关键词索引也用内存替身（不写 ./data/bm25_corpus.json）
    fake_keyword = InMemoryKeywordIndex()
    override_embedding_client(fake_embedder)
    override_vector_store(fake_store)
    override_keyword_index(fake_keyword)
    try:
        with TestClient(app) as c:
            # 暴露库路径，供需要直接改库的测试（如提升 admin）独立连接使用
            c.db_path = str(db_path)
            # 暴露 RAG 替身，供断言 embedding 调用 / 直接检查向量库
            c.embedder = fake_embedder
            c.vector_store = fake_store
            c.keyword_index = fake_keyword
            yield c
    finally:
        app.dependency_overrides.clear()
        override_embedding_client(None)
        override_vector_store(None)
        override_keyword_index(None)
        import asyncio

        asyncio.run(engine.dispose())


@pytest.fixture
def fake_llm(client) -> tuple[TestClient, FakeLLMClient]:
    """在已登录可测的 client 上注入假 LLM，绝不打真实网络。

    用法：client, llm = fake_llm；llm.answer / llm.error / llm.fail_times 可现场改。
    """

    fake = FakeLLMClient()
    app.dependency_overrides[get_llm_client] = lambda: fake
    try:
        yield client, fake
    finally:
        app.dependency_overrides.pop(get_llm_client, None)


@pytest.fixture
def rag_llm(fake_llm) -> tuple[TestClient, FakeLLMClient]:
    """RAG 测试用：client + 可检视 calls 的 FakeLLM（fake_llm 的语义别名）。"""
    return fake_llm
