"""第 7 周：低相关候选过滤测试。

问题：向量库不管相似度多低都会强行返回 top_k 个结果。无答案问题
（「CEO 手机号是多少」）也会拿回一串距离 0.4+ 的噪声块，导致两路皆空的
拒答短路永远不触发，只能赌 LLM 自觉不编。

做法：在**融合之前**对每一路独立过滤（融合后分数量纲已混，无法再判）——
- 向量距离必须 <= 阈值（相似度 = 1-距离，阈值用 eval 集校准）；
- BM25 分必须 >= 下限（无词面重合时不返回，常见词给的小分也要挡）。
"""

from app.services.keyword_index import KeywordHit
from app.services.retrieval import (
    filter_keyword_hits,
    filter_vector_hits,
)
from app.services.vector_store import ChunkHit


def test_vector_distance_over_threshold_dropped():
    hits = [ChunkHit(1, 0, "a", 0.2), ChunkHit(1, 1, "b", 0.42), ChunkHit(1, 2, "c", 0.6)]
    kept = filter_vector_hits(hits, max_distance=0.4)
    assert [h.chunk_idx for h in kept] == [0]


def test_keyword_score_below_threshold_dropped():
    hits = [
        KeywordHit(1, 0, "a", 6.0),
        KeywordHit(1, 1, "b", 2.0),
        KeywordHit(1, 2, "c", 0.5),
    ]
    kept = filter_keyword_hits(hits, min_score=3.0)
    assert [h.chunk_idx for h in kept] == [0]


def test_filters_keep_order():
    hits = [ChunkHit(1, i, "a", d) for i, d in enumerate([0.1, 0.5, 0.2])]
    kept = filter_vector_hits(hits, max_distance=0.4)
    assert [h.distance for h in kept] == [0.1, 0.2]
