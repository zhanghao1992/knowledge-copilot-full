"""第 7 周：BM25 关键词检索测试（补上纯向量对「型号/编号/人名」不敏感的盲区）。

- 中文用 jieba 分词；英文/数字 token（E5023、A17-pro）整体保留，不被中文字符吞掉。
- 检索必须按 owner 隔离（和向量库同一根 IDOR 防线）。
- 重新索引同一文档是「替换」语义：旧块删掉，不残留、不翻倍。
"""

import pytest

from app.services.keyword_index import (
    InMemoryKeywordIndex,
    PersistentKeywordIndex,
    tokenize,
)


def test_tokenize_keeps_ascii_codes_intact():
    # 错误码 / 型号必须作为完整 token，BM25 才能精确命中
    assert "e5023" in tokenize("错误码 E5023 是网关超时")
    assert "网关" in tokenize("错误码 E5023 是网关超时")
    toks = tokenize("iPhone15-Pro 的摄像头")
    assert "iphone15-pro" in " ".join(toks) or any(
        "iphone15" in t for t in toks
    )


def test_search_ranks_exact_code_doc_first():
    idx = InMemoryKeywordIndex()
    idx.upsert_document(
        doc_id=1,
        owner_id=1,
        chunks=["这是一段讲年假制度的普通文档，内容完全不同"],
        metadatas=[{"chunk_idx": 0}],
    )
    idx.upsert_document(
        doc_id=2,
        owner_id=1,
        chunks=["错误码 E5023 表示网关超时，请稍后重试。"],
        metadatas=[{"chunk_idx": 0}],
    )
    hits = idx.search(query="E5023 是什么意思", owner_id=1, top_k=4)
    assert hits
    assert hits[0].doc_id == 2
    # BM25 分越大越相关（和向量 distance 语义相反，融合层各自先转成「名次」）
    assert hits[0].score > 0


def test_owner_isolation_in_keyword_search():
    idx = InMemoryKeywordIndex()
    idx.upsert_document(
        doc_id=1, owner_id=2, chunks=["黑曜石项目的机密预算"], metadatas=[{"chunk_idx": 0}]
    )
    assert idx.search(query="黑曜石预算", owner_id=1, top_k=4) == []
    assert idx.search(query="黑曜石预算", owner_id=2, top_k=4)[0].doc_id == 1


def test_reindex_replaces_old_chunks():
    idx = InMemoryKeywordIndex()
    idx.upsert_document(
        doc_id=1, owner_id=1,
        chunks=["旧块甲", "旧块乙", "旧块丙"],
        metadatas=[{"chunk_idx": i} for i in range(3)],
    )
    idx.upsert_document(
        doc_id=1, owner_id=1,
        chunks=["新内容只有一块"],
        metadatas=[{"chunk_idx": 0}],
    )
    hits = idx.search(query="旧块甲", owner_id=1, top_k=10)
    assert all(h.doc_id != 1 for h in hits)
    hits2 = idx.search(query="新内容", owner_id=1, top_k=10)
    assert len(hits2) == 1 and hits2[0].doc_id == 1


def test_delete_document_and_empty_corpus():
    idx = InMemoryKeywordIndex()
    idx.upsert_document(1, 1, ["年假有十二天"], [{"chunk_idx": 0}])
    idx.delete_document(1)
    assert idx.search(query="年假", owner_id=1, top_k=4) == []
    # 空查询 / 空语料不炸
    assert idx.search(query="", owner_id=9, top_k=4) == []


def test_chunk_count_must_match_metadata():
    idx = InMemoryKeywordIndex()
    with pytest.raises(ValueError):
        idx.upsert_document(1, 1, ["a", "b"], [{"chunk_idx": 0}])


def test_get_parent_text_returns_section_context():
    """父块（整节原文）只存在 BM25 语料侧，向量命中后用它查表喂 LLM。"""
    idx = InMemoryKeywordIndex()
    idx.upsert_document(
        doc_id=5,
        owner_id=1,
        chunks=["子块一", "子块二"],
        metadatas=[
            {"chunk_idx": 0, "parent_text": "# 年假\n年假有十二天。子块一", "section": "年假"},
            {"chunk_idx": 1, "parent_text": "# 年假\n年假有十二天。子块二", "section": "年假"},
        ],
    )
    assert "年假有十二天" in idx.get_parent_text(5, 0)
    assert idx.get_parent_text(999, 0) is None
    assert idx.get_parent_text(5, 99) is None


def test_persistence_roundtrip(tmp_path):
    """持久化索引：落盘 JSON，新实例能读回并继续按 owner 检索。"""
    path = tmp_path / "bm25.json"
    idx = PersistentKeywordIndex(str(path))
    idx.upsert_document(
        doc_id=7, owner_id=3, chunks=["错误码 E5023 网关超时"], metadatas=[{"chunk_idx": 2}]
    )

    reloaded = PersistentKeywordIndex(str(path))
    hits = reloaded.search(query="E5023", owner_id=3, top_k=1)
    assert len(hits) == 1
    assert hits[0].doc_id == 7 and hits[0].chunk_idx == 2


def test_small_corpus_uses_adaptive_floor_so_rare_code_is_kept():
    """单文档小语料里罕见错误码的 BM25 分天然偏低（IDF/avgdl 随语料规模变），
    固定 3.0 阈值会把真正的编号命中误杀。小库应放宽、随文档数收敛到上限。"""
    idx = InMemoryKeywordIndex()
    idx.upsert_document(
        doc_id=10, owner_id=22,
        chunks=["错误码 E5023 表示网关超时，60 秒内自动恢复。",
                "年假可以拆开休，最少半天。"],
        metadatas=[{"chunk_idx": 0, "section": "错误码表"},
                   {"chunk_idx": 1, "section": "年假制度"}],
    )
    # 实测该语料下 E5023 命中分约 2.3~2.8（< 旧的固定 3.0）
    hits = idx.search(query="错误码 E5023 是什么意思", owner_id=22, top_k=4)
    assert hits, "小语料的编号命中不应被固定阈值误杀"
    assert hits[0].chunk_idx == 0


def test_adaptive_floor_converges_to_configured_max_on_large_corpus():
    """语料文档数足够多时，自适应下限应收敛到配置上限 3.0（eval 校准值）。"""
    from app.services.keyword_index import adaptive_min_score

    assert adaptive_min_score(1) < adaptive_min_score(4)
    assert adaptive_min_score(8) == pytest.approx(3.0)
    assert adaptive_min_score(100) == pytest.approx(3.0)
