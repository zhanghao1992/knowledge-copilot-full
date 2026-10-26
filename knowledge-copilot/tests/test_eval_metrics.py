"""检索离线评测指标纯函数测试：Recall@k（命中率）与 MRR（平均倒数排名）。

这两个是不调模型、不打网络的离线指标，用来量化「检索得准不准」：
- Recall@k / hit_rate：正确章节有没有出现在前 k 条里，只管在不在、不管排第几；
- MRR：看第一次命中排第几名（第 1 名贡献 1，第 3 名贡献 1/3，没命中 0）再求平均，
  惩罚「正确答案排在很后面」。同节多子块只算第一次命中；无答案题不计入分母。
"""

from dataclasses import dataclass

from app.eval.metrics import evaluate_retrieval


@dataclass
class _R:
    section: str | None


def _retriever(mapping: dict):
    return lambda q: [_R(s) for s in mapping[q]]


def test_hit_rate_and_mrr_basic():
    cases = [
        {"question": "a", "expected_section": "X"},  # 第 1 名命中 → RR=1
        {"question": "b", "expected_section": "Y"},  # 第 3 名命中 → RR=1/3
        {"question": "c", "expected_section": "Z"},  # 未命中
    ]
    r = _retriever({
        "a": ["X", "Q", "Q"],
        "b": ["Q", "Q", "Y"],
        "c": ["Q", "Q", "Q"],
    })
    m = evaluate_retrieval(cases, r, k=4)
    assert m.n == 3
    assert m.hit_rate == 2 / 3
    assert m.mrr == (1 + 1 / 3) / 3


def test_hit_outside_topk_counts_as_miss():
    cases = [{"question": "a", "expected_section": "X"}]
    r = _retriever({"a": ["Q", "Q", "Q", "Q", "X"]})  # 第 5 名
    assert evaluate_retrieval(cases, r, k=4).hit_rate == 0.0


def test_unanswerable_cases_excluded_from_retrieval_scoring():
    cases = [
        {"question": "a", "expected_section": "X"},
        {"question": "b", "expected_section": None},  # 无答案型，不应计入分母
    ]
    r = _retriever({"a": ["X"], "b": []})
    m = evaluate_retrieval(cases, r, k=4)
    assert m.n == 1
    assert m.hit_rate == 1.0


def test_first_match_rank_used_when_section_repeats():
    # 同一小节切成多个子块，第一次出现的名次才算 RR
    cases = [{"question": "a", "expected_section": "X"}]
    r = _retriever({"a": ["Q", "X", "X"]})
    assert evaluate_retrieval(cases, r, k=4).mrr == 0.5
