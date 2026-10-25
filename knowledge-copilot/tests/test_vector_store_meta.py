"""第 7 周：向量库 metadata 扩展测试。

结构化切块的溯源信息（章节名、标题链、字符位置）要随子块一起入库，
检索时才能返回可点开的来源。父块（整节原文）可能很长，不进 Chroma
metadata（只收标量且不宜塞大文本），由 BM25 语料侧统一持有。
"""

import pytest

from app.services.vector_store import InMemoryVectorStore


def test_upsert_keeps_optional_metadata_on_chunks():
    store = InMemoryVectorStore()
    store.upsert_document(
        doc_id=1,
        owner_id=7,
        chunks=["子块文本"],
        embeddings=[[1.0, 0.0]],
        metadatas=[
            {
                "section": "年假制度",
                "section_path": ["员工手册", "考勤", "年假制度"],
                "char_start": 120,
            }
        ],
    )
    hits = store.search(query_embedding=[1.0, 0.0], owner_id=7, top_k=1)
    assert len(hits) == 1
    assert hits[0].section == "年假制度"
    assert hits[0].section_path == ["员工手册", "考勤", "年假制度"]
    assert hits[0].char_start == 120


def test_upsert_without_metadata_still_works():
    """不传 metadatas（旧调用/兼容路径）时溯源字段为 None，不报错。"""
    store = InMemoryVectorStore()
    store.upsert_document(
        doc_id=1, owner_id=1, chunks=["x"], embeddings=[[1.0, 0.0]]
    )
    hits = store.search(query_embedding=[1.0, 0.0], owner_id=1, top_k=1)
    assert hits[0].section is None
    assert hits[0].char_start is None


def test_metadata_mismatch_raises():
    store = InMemoryVectorStore()
    with pytest.raises(ValueError):
        store.upsert_document(
            doc_id=1,
            owner_id=1,
            chunks=["a", "b"],
            embeddings=[[1.0]],
            metadatas=[{"chunk_idx": 0}],  # 数量对不上
        )
