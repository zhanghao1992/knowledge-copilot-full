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
    def rerank(self, question: str, candidates: list[ScoredChunk]) -> list[ScoredChunk]: ...


class LocalCrossEncoderReranker:
    """sentence-transformers CrossEncoder 本地重排（惰性加载，测试不付模型代价）。"""

    def __init__(self, model_name: str) -> None:
        self.model_name = model_name
        self._model = None

    def _get_model(self):
        if self._model is None:
            from sentence_transformers import CrossEncoder

            self._model = CrossEncoder(self.model_name)
        return self._model

    def rerank(
        self, question: str, candidates: list[ScoredChunk]
    ) -> list[ScoredChunk]:
        if not candidates:
            return []
        model = self._get_model()
        pairs = [[question, c.text] for c in candidates]
        scores = model.predict(pairs)
        scored = list(zip(candidates, scores, strict=True))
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
