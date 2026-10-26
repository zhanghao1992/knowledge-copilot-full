"""检索层评测指标（第 7 周，纯函数，不调 LLM、跑得快）。

- Hit Rate / Recall@k：正确片段是否出现在 top-k 里（「找没找对」）。
- MRR（平均倒数排名）：正确片段第一次出现的名次倒数 1/rank，衡量「排得靠不靠前」。
- 命中判定：本学习项目以「小节（section）」为正确性粒度——
  检索到的块属于黄金小节即算命中（一个小节会被切成多个子块）。

日常迭代主要跑这两个指标（秒级、零成本）；生成层质量（忠实度/拒答）才需要
LLM-as-judge 或人工，低频跑。

另一类常见指标 Context Precision（上下文精确率，本项目暂未实现）：衡量 top-k
里「相关块是否排在无关块前面、噪声占比多大」，思路是按命中位置做加权平均。
它和 Recall 互补——Recall 管「有没有捞到」，Precision 管「捞进来的噪声多不多」；
但逐条判定相关性往往需要人工标注或 LLM 打分，成本高，故学习项目先用零成本的
Recall@k + MRR 覆盖「捞没捞到、排得靠不靠前」两个最关键信号。

为什么离线评测坚持不调 LLM：① 确定性——同一版代码跑两遍分数必须一致，
否则你无法判断分数变化来自改动还是模型随机性；② 零成本、秒级，才能做到
「每改一个参数就跑一遍」。正确迭代姿势是单变量对照：一次只改一处
（切块大小 / 阈值 / 是否开 rerank），用同一批 case 的数字决定取舍，
而不是凭「感觉回答变好了」。
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class RetrievalMetrics:
    """一批评测 case 的聚合结果。

    字段：
    - n：实际参与计分的问题数（无答案问题不计入）；
    - hit_rate：即 Recall@k，取值 0~1。只关心「正确小节有没有进 top-k」，
      不管它排第几。例：10 个问题里 8 个的 top4 中含黄金小节，则 Recall@4=0.8；
    - mrr：Mean Reciprocal Rank，取值 0~1。每条问题取「第一个正确结果名次的
      倒数」（第 1 名=1、第 2 名=0.5、第 3 名≈0.33、没命中=0），再对全部
      问题求平均。它惩罚正确结果排得靠后——Recall 相同的两套方案，
      MRR 更高的那个把答案放得更靠前，喂给 LLM 的上下文质量更好。
    """

    n: int
    hit_rate: float
    mrr: float

    def as_row(self, k: int = 4) -> dict:
        """转成适合打印/写 CSV 的一行（分数保留 3 位小数），k 只用于列名。"""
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

    为什么按「小节」而不是「子块文本」判等：一个小节常被切成多个子块，
    要求黄金答案逐字等于某个子块会误伤所有合理切分；属于同一小节即算命中，
    评测关注的是「有没有检索到正确章节」，与切块实现解耦。
    """
    if section_of is None:
        # 注：这里用 lambda 只是给可选参数一个轻量默认值，noqa 关掉风格告警
        section_of = lambda item: getattr(item, "section", None)  # noqa: E731

    hits = 0  # Recall@k 的分子：top-k 内含黄金小节的问题数
    reciprocal_rank_sum = 0.0  # 各问题 1/首命中名次 的累加（MRR 的分子）
    scored = 0
    for case in cases:
        expected = case.get("expected_section")
        if not expected:
            continue  # 无答案型问题进生成层的拒答统计，不进检索命中统计
        scored += 1
        results = list(retrieve(case["question"]))[:k]  # 只看前 k 条，模拟真实拼上下文
        for rank, item in enumerate(results, start=1):  # 名次从 1 开始
            if section_of(item) == expected:
                hits += 1
                reciprocal_rank_sum += 1.0 / rank
                # 只认第一个命中：一条问题在 Recall 里最多计一次，
                # MRR 也只取首命中名次（后面再命中不加分）
                break
    if scored == 0:
        # 没有可计分 case 时避免 0/0；n=0 也提醒调用方「这批评测是空跑」
        return RetrievalMetrics(n=0, hit_rate=0.0, mrr=0.0)
    return RetrievalMetrics(
        n=scored,
        hit_rate=hits / scored,  # Recall@k = 命中问题数 / 总问题数
        mrr=reciprocal_rank_sum / scored,  # MRR = 倒数排名的算术平均
    )
