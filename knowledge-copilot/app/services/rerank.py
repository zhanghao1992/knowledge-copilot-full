"""重排（第 7 周，可选增强）：两阶段检索的第二阶段——慢而准的 cross-encoder。

为什么需要它：向量/BM25 召回都是「双塔」思路——query 和文档各自编码再比距离，
快但交互浅。cross-encoder 把 (query, 候选块) **拼在一起**送进模型打分，
两者在模型内部充分注意，相关度判断准得多；代价是慢，所以绝不能对全库做，
只对粗召回的十几二十条算一遍（这也是「召回多、精排少」的原因）。

默认关闭（APP_RERANK_ENABLED=false）：本地没下模型时全链路照常工作；
eval 对照时再打开，用数字决定要不要付这份延迟（一次只改一个变量）。
"""

from typing import Protocol

from app.services.retrieval import ScoredChunk


class Reranker(Protocol):
    """重排器接口契约（≈ TS interface）；可替换成 API 重排服务或假实现。"""

    def rerank(self, question: str, candidates: list[ScoredChunk]) -> list[ScoredChunk]:
        """对粗召回候选重新打分排序。

        参数：question 为改写后的检索问题；candidates 为融合/门控后的少量候选。
        返回：按 rerank_score 降序的同批候选（原地写入 rerank_score 字段）。
        """
        ...


class LocalCrossEncoderReranker:
    """sentence-transformers CrossEncoder 本地重排（惰性加载，测试不付模型代价）。"""

    def __init__(self, model_name: str) -> None:
        self.model_name = model_name
        self._model = None  # 惰性加载，理由同 embedding：测试/未启用时不付模型代价

    def _get_model(self):
        """第一次 rerank 时才加载 cross-encoder 权重（也是 CPU 阻塞活，量大时可同样入线程池）。"""
        if self._model is None:
            from sentence_transformers import CrossEncoder

            self._model = CrossEncoder(self.model_name)
        return self._model

    def rerank(
        self, question: str, candidates: list[ScoredChunk]
    ) -> list[ScoredChunk]:
        """cross-encoder 精排：(问题, 子块) 成对送入，按模型相关度分整体重排。

        与双塔的关键区别：这里 query 和候选文本拼进同一次前向计算，注意力
        可以在两者的每个 token 之间流动，判断更准；但每个候选都要算一次，
        N 个候选 = N 次推理，所以只对粗召回后的小候选集做，绝不能全库跑。
        """
        if not candidates:
            return []
        model = self._get_model()
        # predict 支持批量 pair：[[query, doc1], [query, doc2] ...]
        pairs = [[question, c.text] for c in candidates]
        scores = model.predict(pairs)
        scored = list(zip(candidates, scores, strict=True))
        # 相关度分越大越靠前（与向量 distance 方向相反，注意别混用排序键）
        scored.sort(key=lambda x: float(x[1]), reverse=True)
        ranked: list[ScoredChunk] = []
        for c, score in scored:
            c.rerank_score = float(score)
            ranked.append(c)
        return ranked


_reranker_sentinel = object()
_reranker: Reranker | object | None = _reranker_sentinel


def get_reranker() -> Reranker | None:
    """进程级单例；未启用时为 None（检索管线退化为纯 RRF 融合）。

    用 sentinel 区分「尚未初始化」和「测试显式注入了 None（关闭重排）」。
    """
    global _reranker
    if _reranker is _reranker_sentinel:
        from app.core.config import settings

        _reranker = (
            LocalCrossEncoderReranker(settings.rerank_model)
            if settings.rerank_enabled
            else None
        )
    return _reranker  # type: ignore[return-value]


def override_reranker(reranker: Reranker | None) -> None:
    """测试注入替身（传 None 表示显式关闭）。"""
    global _reranker
    _reranker = reranker
