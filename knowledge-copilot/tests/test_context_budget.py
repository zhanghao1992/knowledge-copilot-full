"""第 7 周：上下文预算裁剪测试。

模型窗口有限，检索回来的父块不能无脑全塞。规则（与「从尾部硬切」相反）：
1. 按相关度**从低到高**整块丢弃，永远保留最相关的块；
2. 丢块仍超预算时，才在最不相关的块内部做句子级压缩，且优先保留含问题关键词的句子；
3. 最相关的第 1 块即使单独超预算也要做句内压缩而不是整体丢弃（不能空上下文）。
"""

from app.services.context_budget import estimate_tokens, fit_context
from app.services.retrieval import ScoredChunk


def _c(doc_id, text, rrf=0.1):
    return ScoredChunk(doc_id=doc_id, chunk_idx=0, text=text, parent_text=text,
                       section=f"s{doc_id}", rrf_score=rrf)


def test_estimate_tokens_positive_and_monotonic():
    assert estimate_tokens("") == 0
    assert estimate_tokens("年假") >= 1
    assert estimate_tokens("年假" * 100) > estimate_tokens("年假")


def test_under_budget_keeps_all_in_relevance_order():
    chunks = [_c(1, "甲", 0.9), _c(2, "乙", 0.5), _c(3, "丙", 0.3)]
    kept = fit_context(chunks, question="x", max_tokens=10000)
    assert [c.doc_id for c in kept] == [1, 2, 3]


def test_over_budget_drops_least_relevant_blocks_first():
    chunks = [
        _c(1, "最相关的内容 " * 20, 0.9),
        _c(2, "中等相关内容 " * 20, 0.5),
        _c(3, "最不相关的填充内容 " * 20, 0.3),
    ]
    # 预算只够约 1.5 个块
    kept = fit_context(chunks, question="内容", max_tokens=40)
    assert 1 in [c.doc_id for c in kept]          # 最相关必留
    assert 3 not in [c.doc_id for c in kept]      # 最不相关先被整块丢掉


def test_single_oversized_block_is_compressed_not_dropped():
    big = _c(1, "错误码 E5023 网关超时。" + "无关填充。" * 100, 0.9)
    kept = fit_context([big], question="E5023 是什么", max_tokens=30)
    assert len(kept) == 1
    # 压缩后含问题关键信息，且没有把关键句切掉
    assert "E5023" in kept[0].parent_text
    assert estimate_tokens("\n".join(c.parent_text for c in kept)) <= 60


def test_empty_input():
    assert fit_context([], question="x", max_tokens=100) == []
