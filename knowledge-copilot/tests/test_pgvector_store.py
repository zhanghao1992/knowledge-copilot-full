"""第 11 周 pgvector 骨架的离线单测：**不连 PostgreSQL**。

用 FakeExecutor 记录发出的 SQL 与参数，把「属主隔离写进 WHERE、幂等先删后插、
<=> 余弦排序、结果映射回 ChunkHit、开关不静默回退」这些语义钉住。
真库 A/B 召回回归按用户拍板留到 W12，所以这里一行都不碰数据库。
"""

import pytest

from app.core import config
from app.services.pgvector_store import PATH_SEP, PgVectorStore, build_pgvector_store
from app.services.vector_store import (
    ChromaVectorStore,
    get_vector_store,
    override_vector_store,
)
from scripts.week11_pgvector_migrate import apply_migration, normalize_payload


class FakeExecutor:
    """记录 (sql, params)；SELECT 时返回预置行，写操作返回空列表。"""

    def __init__(self, rows: list[dict] | None = None) -> None:
        self.calls: list[tuple[str, object]] = []
        self.rows = rows or []

    def execute(self, sql: str, params=None) -> list[dict]:
        self.calls.append((sql, params))
        return self.rows if "SELECT" in sql else []


class _AmbiguousArray:
    """模拟 numpy ndarray：真值判断抛错、可迭代出行（复现 dry-run 踩到的坑）。"""

    def __init__(self, rows: list) -> None:
        self._rows = rows

    def __bool__(self) -> bool:
        raise ValueError("The truth value of an array is ambiguous")

    def __iter__(self):
        return iter(self._rows)


def test_normalize_payload_handles_numpy_like_embeddings() -> None:
    """Chroma 的 embeddings 是 ndarray，`x or []` 会炸；必须显式判 None。"""
    raw = {
        "documents": ["a", "b"],
        "metadatas": [{"doc_id": 1, "owner_id": 1, "chunk_idx": 0}] * 2,
        "embeddings": _AmbiguousArray([[0.1, 0.2], [0.3, 0.4]]),
    }
    documents, metadatas, vectors = normalize_payload(raw)
    assert documents == ["a", "b"]
    assert len(metadatas) == 2
    assert vectors == [[0.1, 0.2], [0.3, 0.4]]
    assert normalize_payload({}) == ([], [], [])


def test_upsert_deletes_then_inserts_with_owner_and_metadata() -> None:
    """幂等重灌：先按 doc_id 删，再批量插；owner 与溯源字段都进参数。"""
    ex = FakeExecutor()
    store = PgVectorStore(ex, table="document_chunks", dimensions=2)

    written = store.upsert_document(
        doc_id=7,
        owner_id=3,
        chunks=["甲", "乙"],
        embeddings=[[0.1, 0.2], [0.3, 0.4]],
        metadatas=[
            {"section": "办公设备", "section_path": ["章", "节"], "char_start": 0},
            {},
        ],
    )

    assert written == 2
    assert len(ex.calls) == 2
    delete_sql, delete_params = ex.calls[0]
    assert "DELETE FROM document_chunks" in delete_sql
    assert delete_params == {"doc_id": 7}

    insert_sql, insert_params = ex.calls[1]
    assert "CAST(:embedding AS vector)" in insert_sql
    assert isinstance(insert_params, list) and len(insert_params) == 2
    first = insert_params[0]
    assert first["owner_id"] == 3
    assert first["doc_id"] == 7
    assert first["chunk_idx"] == 0
    assert first["embedding"] == "[0.1,0.2]"
    assert first["section"] == "办公设备"
    assert first["section_path"] == f"章{PATH_SEP}节"
    assert first["char_start"] == 0
    assert insert_params[1]["section"] is None


def test_upsert_validates_shapes_dimensions_and_finite_values() -> None:
    """长度不一致 / 维度不符 / NaN 都在写入前拦下，不把坏数据灌进向量库。"""
    ex = FakeExecutor()
    store = PgVectorStore(ex, dimensions=2)

    with pytest.raises(ValueError, match="数量必须一致"):
        store.upsert_document(doc_id=1, owner_id=1, chunks=["a"], embeddings=[])
    with pytest.raises(ValueError, match="数量必须一致"):
        store.upsert_document(
            doc_id=1, owner_id=1, chunks=["a"], embeddings=[[0.1, 0.2]], metadatas=[]
        )
    with pytest.raises(ValueError, match="维度"):
        store.upsert_document(doc_id=1, owner_id=1, chunks=["a"], embeddings=[[1.0]])
    with pytest.raises(ValueError, match="NaN"):
        store.upsert_document(
            doc_id=1, owner_id=1, chunks=["a"], embeddings=[[float("nan"), 0.0]]
        )
    assert ex.calls == []  # 校验失败不应发出任何 SQL


def test_upsert_empty_chunks_only_deletes() -> None:
    """空正文只清旧块、不插新块，返回 0（与 Chroma 版语义一致）。"""
    ex = FakeExecutor()
    written = PgVectorStore(ex, dimensions=2).upsert_document(
        doc_id=4, owner_id=1, chunks=[], embeddings=[]
    )

    assert written == 0
    assert len(ex.calls) == 1
    assert "DELETE" in ex.calls[0][0]


def test_delete_document_targets_doc_id() -> None:
    ex = FakeExecutor()
    PgVectorStore(ex, dimensions=2).delete_document(11)

    sql, params = ex.calls[0]
    assert "DELETE FROM document_chunks WHERE doc_id = :doc_id" in sql
    assert params == {"doc_id": 11}


def test_search_filters_owner_orders_by_cosine_distance_and_maps_hits() -> None:
    """越权防线在 SQL 里；结果按 distance 升序并还原成 ChunkHit。"""
    rows = [
        {
            "doc_id": 9,
            "chunk_idx": 1,
            "text": "远",
            "section": None,
            "section_path": None,
            "char_start": None,
            "distance": 0.8,
        },
        {
            "doc_id": 9,
            "chunk_idx": 0,
            "text": "近",
            "section": "S1",
            "section_path": f"章{PATH_SEP}节",
            "char_start": 0,
            "distance": 0.2,
        },
    ]
    ex = FakeExecutor(rows)
    hits = PgVectorStore(ex, dimensions=2).search(
        query_embedding=[0.1, 0.2], owner_id=42, top_k=5
    )

    sql, params = ex.calls[0]
    assert "WHERE owner_id = :owner_id" in sql  # 属主隔离是 SQL 硬约束
    assert "<=>" in sql and "ORDER BY distance" in sql and "LIMIT :top_k" in sql
    assert params == {"query_embedding": "[0.1,0.2]", "owner_id": 42, "top_k": 5}
    assert [h.text for h in hits] == ["近", "远"]
    assert hits[0].distance == 0.2
    assert hits[0].doc_id == 9 and hits[0].chunk_idx == 0
    assert hits[0].section_path == ["章", "节"]
    assert hits[1].section_path is None


def test_search_short_circuits_and_validates_query() -> None:
    ex = FakeExecutor()
    store = PgVectorStore(ex, dimensions=2)

    assert store.search(query_embedding=[0.1, 0.2], owner_id=1, top_k=0) == []
    assert ex.calls == []
    with pytest.raises(ValueError, match="维度"):
        store.search(query_embedding=[0.1], owner_id=1)


def test_rejects_invalid_table_name() -> None:
    with pytest.raises(ValueError, match="表名"):
        PgVectorStore(FakeExecutor(), table="chunks; DROP TABLE users")


def test_build_defaults_to_real_executor_and_reads_settings(monkeypatch) -> None:
    """W12 起默认执行器自动接入；这里用假执行器替换默认构造，配置确实传到实现。"""
    ex = FakeExecutor()
    # 默认执行器是 psycopg 真实连接（离线测试不碰数据库）；build_* 内部是
    # 函数内延迟 import，打桩源模块属性即可在下次 import 时拿到假执行器。
    import app.services.pg_executor as pg_executor

    monkeypatch.setattr(pg_executor, "PsycopgSqlExecutor", lambda: ex)

    monkeypatch.setattr(config.settings, "pgvector_table", "custom_chunks")
    monkeypatch.setattr(config.settings, "pgvector_dimensions", 2)
    build_pgvector_store().upsert_document(
        doc_id=1, owner_id=1, chunks=["a"], embeddings=[[0.1, 0.2]]
    )
    assert "custom_chunks" in ex.calls[0][0]


def test_get_vector_store_honours_backend_switch(monkeypatch) -> None:
    """默认 chroma 行为零变化；切到 pgvector 走真实执行器构造，绝不静默回退 Chroma。"""
    ex = FakeExecutor()
    import app.services.pg_executor as pg_executor

    override_vector_store(None)
    try:
        monkeypatch.setattr(config.settings, "vector_backend", "chroma")
        assert isinstance(get_vector_store(), ChromaVectorStore)

        override_vector_store(None)
        monkeypatch.setattr(config.settings, "vector_backend", "pgvector")
        monkeypatch.setattr(pg_executor, "PsycopgSqlExecutor", lambda: ex)
        store = get_vector_store()
        assert isinstance(store, PgVectorStore)
    finally:
        override_vector_store(None)  # 全局单例，必须还原，别污染后面的测试


def test_apply_migration_writes_each_document_once(monkeypatch) -> None:
    """搬迁脚本：按 doc_id 排序逐个重灌，Chroma 拍平的 section_path 不被拆坏。"""
    groups = {
        2: {
            "owner_id": 1,
            "rows": [
                {
                    "chunk_idx": 0,
                    "text": "a",
                    "meta": {"section_path": f"章{PATH_SEP}节"},
                    "embedding": [0.1, 0.2],
                }
            ],
        },
        1: {
            "owner_id": 1,
            "rows": [
                {"chunk_idx": 0, "text": "b", "meta": {}, "embedding": [0.3, 0.4]},
                {"chunk_idx": 1, "text": "c", "meta": {}, "embedding": [0.5, 0.6]},
            ],
        },
    }
    monkeypatch.setattr(config.settings, "pgvector_table", "document_chunks")
    monkeypatch.setattr(config.settings, "pgvector_dimensions", 2)

    ex = FakeExecutor()
    assert apply_migration(groups, ex) == 3
    deletes = [params for sql, params in ex.calls if "DELETE" in sql]
    assert [params["doc_id"] for params in deletes] == [1, 2]
    inserts = [params for sql, params in ex.calls if "INSERT" in sql]
    assert len(inserts) == 2
    assert [row["text"] for row in inserts[0]] == ["b", "c"]
    assert inserts[1][0]["section_path"] == f"章{PATH_SEP}节"
