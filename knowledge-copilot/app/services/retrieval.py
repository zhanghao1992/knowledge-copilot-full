"""检索融合层（第 7 周）：向量召回 + BM25 召回 → RRF 融合 → 可选重排。

为什么两路不能直接加分数：
- 向量路是余弦**距离**（越小越像），BM25 路是相关度分（越大越相关），
  量纲和方向都不同，任何「归一化后相加」都依赖分布假设、容易被某一路主导。
- RRF 只消费每一路排出的**名次**，与绝对分无关，简单稳健、无需调归一化：

      score(d) = Σ 1 / (k + rank_i(d))      # rank 从 1 开始，k 常取 60

融合的唯一键是 (doc_id, chunk_idx)：两路命中同一个子块时分数累加、只保留一条。
"""

from dataclasses import dataclass, field

# RRF 常数：经验值 60。越大，名次差异对结果影响越温和（论文实验里 60 最稳）。
DEFAULT_RRF_K = 60

# 相关性门槛：向量距离上限（相似度 = 1-距离）与 BM25 分下限。
# 这是按 bge-small-zh + 评测语料校准的经验值，换 embedding 模型必须重新校准
# （不同模型的余弦距离分布不同），所以走配置而非写死；挡在融合之前，
# 无答案问题两路皆空时才能正确走拒答短路。
def _vec_max_distance() -> float:
    from app.core.config import settings

    return settings.vector_max_distance


def _kw_min_score() -> float:
    from app.core.config import settings

    return settings.keyword_min_score


def filter_vector_hits(hits, *, max_distance: float | None = None):
    """向量路相关性门槛：距离越小越像，超过上限丢弃（保持原顺序）。

    max_distance 为 None 时读配置 APP_VECTOR_MAX_DISTANCE。提前滤掉「勉强
    有点像」的噪声，避免它们凭排名白拿 RRF 基础分。
    """
    limit = _vec_max_distance() if max_distance is None else max_distance
    return [h for h in hits if h.distance <= limit]


def filter_keyword_hits(hits, *, min_score: float | None = None):
    """BM25 路相关性门槛：分数越大越相关，低于下限丢弃（保持原顺序）。

    min_score 为 None 时读配置；线上传入的通常是 adaptive_min_score
    算出的自适应下限（小语料放宽、大语料收紧）。
    """
    floor = _kw_min_score() if min_score is None else min_score
    return [h for h in hits if h.score >= floor]


@dataclass
class ScoredChunk:
    """融合/重排管线里统一的候选块（与具体召回路解耦）。"""

    doc_id: int
    chunk_idx: int
    text: str  # 子块文本（小块，用于精准命中与重排打分）
    parent_text: str | None = None  # 父块（整节，喂 LLM）
    section: str | None = None
    section_path: list[str] = field(default_factory=list)
    char_start: int | None = None
    # 检索过程分（观察/评估用，不参与融合排序）
    vector_distance: float | None = None
    keyword_score: float | None = None
    rerank_score: float | None = None
    # 融合后的排序依据
    rrf_score: float = 0.0


def reciprocal_rank_fusion(
    *ranked_lists: list[ScoredChunk],
    k: int = DEFAULT_RRF_K,
    top_k: int | None = None,
) -> list[ScoredChunk]:
    """把多路有序候选按 RRF 融合成一路。

    - ranked_lists：每一路都按「自己的相关度」从高到低排好；
    - 同 (doc_id, chunk_idx) 视为同一块，累加名次贡献，元数据取信息更全的那条；
    - 最终按 rrf_score 降序；top_k 截断（None 表示全部返回）。
    """
    merged: dict[tuple[int, int], ScoredChunk] = {}

    for ranked in ranked_lists:
        for rank, hit in enumerate(ranked, start=1):  # 名次从 1 开始
            key = (hit.doc_id, hit.chunk_idx)
            contribution = 1.0 / (k + rank)
            existing = merged.get(key)
            if existing is None:
                # 不修改调用方传进来的对象，复制一份再累加
                hit.rrf_score = contribution
                merged[key] = hit
            else:
                existing.rrf_score += contribution
                # 两路都带回的元数据互补（任一路为 None 就用另一路的）
                for attr in ("parent_text", "section", "char_start"):
                    if getattr(existing, attr) is None:
                        setattr(existing, attr, getattr(hit, attr))
                if not existing.section_path and hit.section_path:
                    existing.section_path = list(hit.section_path)
                if existing.vector_distance is None and hit.vector_distance is not None:
                    existing.vector_distance = hit.vector_distance
                if existing.keyword_score is None and hit.keyword_score is not None:
                    existing.keyword_score = hit.keyword_score

    fused = sorted(merged.values(), key=lambda c: c.rrf_score, reverse=True)
    return fused if top_k is None else fused[:top_k]


def consensus_gate(
    fused: list[ScoredChunk],
    vector_hits: list[ScoredChunk],
    keyword_hits: list[ScoredChunk],
    *,
    strong_keyword_score: float,
) -> list[ScoredChunk]:
    """两路共识门控：解决小语料里 BM25 的 IDF 区分度崩塌。

    问题背景：用户只有一两篇文档时，IDF 几乎不区分「真命中词」和「碰巧出现的
    常见词」——无答案问题（如「CEO 手机号」）也可能在通讯录章节拿到 2.9 的 BM25 分，
    和真命中（2.77）重叠，怎么调绝对阈值都两难。

    规则（eval 集验证：无答案 3/3 拒答、非追问 12/12 命中）：
    1. 两路都召回的块（语义 + 词面双重证据）直接保留，按融合顺序；
    2. 没有任何共识块时，说明可能是纯编号/型号问题（向量盲区），回退保留
       BM25 **高分强命中**（>= 配置上限，大库口径），不保留低分单路噪声；
    3. 既无共识又无强命中 → 空列表，调用方走拒答短路。
    """
    vkeys = {(c.doc_id, c.chunk_idx) for c in vector_hits}
    kkeys = {(c.doc_id, c.chunk_idx) for c in keyword_hits}
    agreed = vkeys & kkeys
    if agreed:
        return [c for c in fused if (c.doc_id, c.chunk_idx) in agreed]
    # 零共识回退：只信关键词一路的罕见词强信号（典型：错误码、型号）
    return [
        c
        for c in keyword_hits
        if (c.keyword_score or 0.0) >= strong_keyword_score
    ]
