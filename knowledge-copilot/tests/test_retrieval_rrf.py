"""第 7 周：RRF（倒数排名融合）纯函数测试。

为什么需要融合：向量一路看「意思相近」，BM25 一路看「词面重合」，
两路分数的量纲完全不同（一个是余弦距离越小越好，一个是 BM25 分越大越好），
不能直接相加。RRF 只看每一路里的**名次**：

    score(d) = Σ 1 / (k + rank_i(d))        # rank 从 1 开始，k 常取 60

两路都靠前的文档融合分最高；只在一路出现也有分（另一路视为缺席不贡献）。
"""

import pytest

from app.services.retrieval import ScoredChunk, reciprocal_rank_fusion


def _hit(doc_id: int, chunk_idx: int, *, text: str = "x", **extra) -> ScoredChunk:
    return ScoredChunk(doc_id=doc_id, chunk_idx=chunk_idx, text=text, **extra)


def test_single_ranked_list_keeps_order():
    fused = reciprocal_rank_fusion(
        [_hit(1, 0), _hit(2, 0), _hit(3, 0)],
    )
    assert [(h.doc_id, h.chunk_idx) for h in fused] == [(1, 0), (2, 0), (3, 0)]


def test_doc_high_in_both_lists_wins_over_one_list_first():
    # (2,0) 在两路里都排第 2；(1,0) 只在向量路排第 1。
    # 2*(1/62) > 1/61，双路命中应排第一。
    vector = [_hit(1, 0), _hit(2, 0), _hit(3, 0)]
    keyword = [_hit(4, 0), _hit(2, 0), _hit(3, 0)]
    fused = reciprocal_rank_fusion(vector, keyword)
    assert fused[0].doc_id == 2
    assert fused[0].chunk_idx == 0


def test_same_chunk_from_both_lists_merged_once_with_best_text():
    """同一 chunk（doc_id+chunk_idx 唯一键）在两路出现只保留一条，取子块文本。"""
    vector = [_hit(1, 0, text="向量路文本")]
    keyword = [_hit(1, 0, text="关键词路文本")]
    fused = reciprocal_rank_fusion(vector, keyword)
    assert len(fused) == 1
    # rrf_score ≈ 2/(60+1)
    assert fused[0].rrf_score == pytest.approx(2 / 61)


def test_rrf_scores_descend_and_respect_top_k():
    vector = [_hit(i, 0) for i in range(10)]
    keyword = [_hit(i, 0) for i in range(5, 15)]
    fused = reciprocal_rank_fusion(vector, keyword, top_k=4)
    assert len(fused) == 4
    scores = [h.rrf_score for h in fused]
    assert scores == sorted(scores, reverse=True)


def test_empty_inputs_return_empty():
    assert reciprocal_rank_fusion() == []
    assert reciprocal_rank_fusion([], []) == []


def test_rank_starts_at_one_not_zero():
    """第 1 名的贡献必须是 1/(k+1)，不是 1/k（名次从 1 起算）。"""
    fused = reciprocal_rank_fusion([_hit(1, 0)], k=60)
    assert fused[0].rrf_score == pytest.approx(1 / 61)


# ---- 第 7 周：共识门控（小语料 IDF 崩塌的对策）----
from app.services.retrieval import consensus_gate  # noqa: E402


def test_consensus_gate_keeps_only_two_road_chunks_when_agreement_exists():
    """两路有共识时只留共识块：单路弱命中（小语料里常见词碰巧 BM25 高分）被滤掉。"""
    fused = [_hit(1, 0), _hit(1, 1), _hit(1, 2)]
    vector = [_hit(1, 0), _hit(1, 2)]
    keyword = [_hit(1, 0), _hit(1, 1)]
    # 只有 (1,0) 两路都有
    out = consensus_gate(fused, vector, keyword, strong_keyword_score=3.0)
    assert [(c.doc_id, c.chunk_idx) for c in out] == [(1, 0)]


def test_consensus_gate_falls_back_to_strong_keyword_when_no_agreement():
    """零共识（如纯编号问题向量路完全没召回）时，BM25 高分强命中仍要保留。"""
    fused = [_hit(1, 0, keyword_score=5.0), _hit(1, 1, keyword_score=1.0)]
    vector = []  # 向量路空
    keyword = [_hit(1, 0, keyword_score=5.0), _hit(1, 1, keyword_score=1.0)]
    out = consensus_gate(fused, vector, keyword, strong_keyword_score=3.0)
    assert [(c.doc_id, c.chunk_idx) for c in out] == [(1, 0)]


def test_consensus_gate_returns_empty_for_unanswerable_noise():
    """无答案问题：无共识 + 只有低分噪声 → 空，触发拒答短路。"""
    fused = [_hit(1, 0, keyword_score=2.9), _hit(1, 1, keyword_score=2.0)]
    out = consensus_gate(fused, [], fused, strong_keyword_score=3.0)
    assert out == []
