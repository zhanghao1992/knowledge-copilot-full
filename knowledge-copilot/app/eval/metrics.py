"""检索层评测指标（第 7 周，纯函数，不调 LLM、跑得快）。

- Hit Rate / Recall@k：正确片段是否出现在 top-k 里（「找没找对」）。
- MRR（平均倒数排名）：正确片段第一次出现的名次倒数 1/rank，衡量「排得靠不靠前」。
- 命中判定：本学习项目以「小节（section）」为正确性粒度——
  检索到的块属于黄金小节即算命中（一个小节会被切成多个子块）。

日常迭代主要跑这两个指标（秒级、零成本）；生成层质量（忠实度/拒答）才需要
LLM-as-judge 或人工，低频跑。
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class RetrievalMetrics:
    n: int
    hit_rate: float
    mrr: float

    def as_row(self, k: int = 4) -> dict:
        return {"n": self.n, f"recall@{k}": round(self.hit_rate, 3),
                "mrr": round(self.mrr, 3)}


def evaluate_retrieval(
    cases: Sequence[dict],
    retrieve: Callable[[str], Sequence],
    *,
    k: int = 4,
    section_of: Callable[[object], str | None] | None = None,
) -> RetrievalMetrics:
    """对每条 case 用 retrieve(question) 取 top-k，检查黄金小节是否在其中。

    - case：{"question", "expected_section"(可空)}；
      expected_section 为 None 的「无答案」问题不参与检索分（没有正确答案可命中）；
    - retrieve：question -> 有序结果列表（真实链路或假实现都行）；
    - section_of：怎么从一条结果取它所属小节，默认取 .section。
    """
    if section_of is None:
        section_of = lambda item: getattr(item, "section", None)  # noqa: E731

    hits = 0
    reciprocal_rank_sum = 0.0
    scored = 0
    for case in cases:
        expected = case.get("expected_section")
        if not expected:
            continue  # 无答案型问题进生成层的拒答统计，不进检索命中统计
        scored += 1
        results = list(retrieve(case["question"]))[:k]
        for rank, item in enumerate(results, start=1):
            if section_of(item) == expected:
                hits += 1
                reciprocal_rank_sum += 1.0 / rank
                break
    if scored == 0:
        return RetrievalMetrics(n=0, hit_rate=0.0, mrr=0.0)
    return RetrievalMetrics(
        n=scored,
        hit_rate=hits / scored,
        mrr=reciprocal_rank_sum / scored,
    )
