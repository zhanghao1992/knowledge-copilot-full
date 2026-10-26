"""BM25 关键词索引（第 7 周）：混合检索的「关键词一路」。

为什么需要它：embedding 对「意思相近」敏感，对**精确 token**（型号 A17-pro、
错误码 E5023、人名、缩写）天然不敏感——这些场景词面重合才靠谱。BM25 基于
词频 / 逆文档频率打分，正好补这个盲区。

实现取舍（学习项目）：
- 用 rank_bm25.BM25Okapi 在内存里按 owner 各建一份索引，写操作（重新索引/删除）
  后让该 owner 的索引惰性重建。语料小（单人几十上百篇）时完全够用；第 11 周迁
  pgvector 后可换成 Postgres 全文检索（tsvector），少维护一套。
- 中文走 jieba 分词；连续英文/数字/连字符（E5023、A17-pro）作为完整 token 保留，
  否则错误码会被切散，精确匹配失效。
- owner 隔离与向量库同一根防线：search 的 owner_id 是必填，索引也按 owner 分开。

注意 BM25 的分数「越大越相关」，而 Chroma 距离「越小越相关」——两路不能直接相加，
融合层（hybrid_search）只取各自的**名次**做 RRF。
"""

import json
import math
import re
from dataclasses import dataclass

from rank_bm25 import BM25Okapi

# 连续的字母/数字/_/-/. 串（含错误码、型号、版本号）整体作为一个 token
_ASCII_TOKEN_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.\-]*")

# 自适应 BM25 门槛（见 adaptive_min_score）：小语料的下限与收敛起点
_SMALL_FLOOR = 1.5
_FLOOR_RAMP_DOCS = 8  # 文档数达到此值后，门槛收敛到配置上限


def adaptive_min_score(doc_count: int, configured_floor: float = 3.0) -> float:
    """按 owner 语料文档数自适应的 BM25 分数下限。

    为什么不能用固定绝对值：BM25 分随 IDF 和 avgdl 变化，而两者都依赖语料规模——
    同一个错误码 token，在只有 1 篇文档的新用户库里可能只有 ~1.6 分（单文档
    N=1 时 IDF 项小），在 10 篇文档的库里有 4.9 分。固定 3.0 会在小库误杀真正的
    编号命中（W7 真实冒烟抓到：E5023 命中 2.77 被阈值挡掉，只剩向量一路）。

    做法：文档数 1 时放宽到 _SMALL_FLOOR，线性收敛到 _FLOOR_RAMP_DOCS 篇时的
    配置上限（eval 集在多文档语料上校准的 3.0，再低会放进无答案噪声）。
    """
    if doc_count <= 0:
        return _SMALL_FLOOR
    if doc_count >= _FLOOR_RAMP_DOCS:
        return configured_floor
    ratio = doc_count / _FLOOR_RAMP_DOCS
    return _SMALL_FLOOR + (configured_floor - _SMALL_FLOOR) * ratio


def tokenize(text: str) -> list[str]:
    """中英混合分词：英文/数字串整体保留并小写，中文交给 jieba。

    jieba.cut 对英文会原样切成连续片段，但为了型号/错误码绝对不被拆散，
    先正则抠出 ASCII token，再对剩余中文片段跑 jieba。
    """
    import jieba

    tokens: list[str] = []
    cursor = 0
    for m in _ASCII_TOKEN_RE.finditer(text):
        if m.start() > cursor:
            zh = text[cursor : m.start()]
            tokens.extend(t for t in jieba.lcut(zh) if t.strip())
        tokens.append(m.group(0).lower())
        cursor = m.end()
    if cursor < len(text):
        tokens.extend(t for t in jieba.lcut(text[cursor:]) if t.strip())
    return tokens


@dataclass(frozen=True)
class KeywordHit:
    """一条 BM25 命中。score 越大越相关（注意与向量 distance 方向相反）。"""

    doc_id: int
    chunk_idx: int
    text: str
    score: float
    section: str | None = None
    parent_text: str | None = None


class _BM25PlusOkapi(BM25Okapi):
    """用 BM25+（Lucene 风格）IDF 的 BM25Okapi。

    rank_bm25 的经典 IDF 是 ln((N-df+0.5)/(df+0.5))：小语料（单人学习库常态）
    下一个词只出现在少数文档时 IDF ≤ 0。库本身用 epsilon*平均IDF 兜底，但
    平均 IDF 本身为负（N=1）时等于没兜；钳 0 又会让罕见词贡献分为 0、被
    「s > 0」过滤——命中错误码 E5023 的文档反而搜不出来。
    BM25+ 公式 ln(1+(N-df+0.5)/(df+0.5)) 恒为正，罕见词 IDF 最大，
    正是关键词检索想要的方向（Lucene/Elasticsearch 的实际做法）。
    """

    def _calc_idf(self, nd):
        """重写基类的 IDF 计算（nd 为「词 -> 含该词的文档数 df」）。

        重写只补机制说明，基类原约定保持不变。
        """
        # BM25+ IDF：N=语料文档数。直觉：一个词出现在越少文档里（df 小），
        # 区分度越高、权重越大；「的/了」这类到处都有的词 IDF 趋近 0。
        # 基类约定：靠副作用写 self.idf（不读返回值）
        for term, freq in nd.items():
            self.idf[term] = math.log1p(
                (self.corpus_size - freq + 0.5) / (freq + 0.5)
            )


class InMemoryKeywordIndex:
    """进程内 BM25：owner -> 语料；改动后标记该 owner 索引待重建（惰性）。"""

    def __init__(self) -> None:
        # owner_id -> list[(doc_id, chunk_idx, text, section, parent_text)]
        self._chunks: dict[int, list[tuple[int, int, str, str | None, str | None]]] = {}
        # owner_id -> (BM25Okapi, 与语料顺序一致的行快照)；脏了就删
        self._bm25: dict[int, tuple] = {}

    def upsert_document(
        self,
        doc_id: int,
        owner_id: int,
        chunks: list[str],
        metadatas: list[dict],
    ) -> int:
        """幂等重灌：先删光该文档旧块再插新块（与向量库语义一致）。"""
        if len(chunks) != len(metadatas):
            raise ValueError("chunks 和 metadatas 数量必须一致")
        rows = self._chunks.setdefault(owner_id, [])
        rows[:] = [r for r in rows if r[0] != doc_id]
        for i, text in enumerate(chunks):
            meta = metadatas[i]
            rows.append(
                (
                    doc_id,
                    int(meta["chunk_idx"]),
                    text,
                    meta.get("section"),
                    meta.get("parent_text"),
                )
            )
        self._bm25.pop(owner_id, None)
        return len(chunks)

    def delete_document(self, doc_id: int) -> None:
        """从所有 owner 语料中移除该文档的子块，并作废相关索引缓存。"""
        # 文档归属哪个 owner 在删除时并不知道，简单起见全 owner 扫一遍
        for owner_id, rows in list(self._chunks.items()):
            before = len(rows)
            rows[:] = [r for r in rows if r[0] != doc_id]
            if len(rows) != before:
                self._bm25.pop(owner_id, None)

    def doc_count(self, owner_id: int) -> int:
        """该 owner 语料里的文档数（去重 doc_id）；供融合层选自适应 BM25 阈值。"""
        return len({r[0] for r in self._chunks.get(owner_id, [])})

    def get_parent_text(self, doc_id: int, chunk_idx: int) -> str | None:
        """按 (doc_id, chunk_idx) 取该子块所属的父块（整节原文）。

        父块只存在本索引（向量库 metadata 不收长文本），向量一路命中后
        通过这里补全喂给 LLM 的上下文。找不到返回 None。
        """
        for rows in self._chunks.values():
            for r_doc, r_idx, _text, _section, parent in rows:
                if r_doc == doc_id and r_idx == chunk_idx:
                    return parent
        return None

    def _ensure_index(self, owner_id: int):
        """惰性建索引：语料未变时复用缓存；写操作已把失效 owner 的缓存 pop 掉。

        返回 (BM25 对象, 行快照)。惰性的意义：重启/连续删除不会立刻为每个
        owner 重算 IDF，只有该 owner 真正发起查询时才付一次分词+建表成本。
        """
        cached = self._bm25.get(owner_id)
        if cached is not None:
            return cached
        rows = self._chunks.get(owner_id, [])
        # BM25 的索引 = 每条语料的分词结果 + 各词 IDF/长度统计，纯内存计算
        corpus = [tokenize(r[2]) for r in rows]
        bm25 = _BM25PlusOkapi(corpus) if corpus else None
        cached = (bm25, rows)
        self._bm25[owner_id] = cached
        return cached

    def search(self, *, query: str, owner_id: int, top_k: int = 20,
               min_score: float = 0.0) -> list[KeywordHit]:
        """对该 owner 的语料跑 BM25 打分，按分降序返回至多 top_k 条 KeywordHit。

        参数：min_score 为绝对分下限（默认 0，只过滤完全无词面重合的块）；
        更高的自适应门槛由调用方（retrieval/rag_service）按语料规模决定。
        空查询或空语料返回 []。
        """
        query = query.strip()
        if not query:
            return []
        bm25, rows = self._ensure_index(owner_id)
        if bm25 is None or not rows:
            return []
        # 这里只挡 0 分（无任何词面重合）；是否够相关由融合层按语料规模
        # 自适应阈值二次判断（见 retrieval.keyword_floor_for / rag_service）。
        # get_scores 内部对每条语料汇总「查询词频 × 该词 IDF」并做文档长度归一。
        scores = bm25.get_scores(tokenize(query))
        ranked = sorted(
            ((float(s), r) for s, r in zip(scores, rows, strict=True) if s > min_score),
            key=lambda x: x[0],
            reverse=True,
        )
        return [
            KeywordHit(
                doc_id=r[0],
                chunk_idx=r[1],
                text=r[2],
                score=s,
                section=r[3],
                parent_text=r[4],
            )
            for s, r in ranked[:top_k]
        ]


class PersistentKeywordIndex(InMemoryKeywordIndex):
    """带 JSON 落盘的 BM25 索引。

    BM25 本身可由语料随时重建，所以只持久化语料行（不持久化分数/索引），
    写操作后立即落盘，进程重启读回文件即可继续检索。
    """

    def __init__(self, path: str) -> None:
        super().__init__()
        self._path = path
        self._load()

    def _load(self) -> None:
        """启动时从 JSON 读回语料（BM25 索引不存，首次查询时按语料重建）。"""
        import os

        if not os.path.exists(self._path):
            return
        with open(self._path, encoding="utf-8") as f:
            raw = json.load(f)
        # JSON 里对象键只能是字符串，owner_id 要转回 int
        for owner_str, rows in raw.items():
            self._chunks[int(owner_str)] = [tuple(r) for r in rows]

    def _flush(self) -> None:
        """把语料原子写入磁盘：先写 .tmp 再 os.replace 改名，进程中途崩溃也
        不会留下写了一半的 JSON（旧文件要么完整在、要么被完整替换）。"""
        import os

        os.makedirs(os.path.dirname(self._path) or ".", exist_ok=True)
        tmp = f"{self._path}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(
                {str(owner): [list(r) for r in rows] for owner, rows in self._chunks.items()},
                f,
                ensure_ascii=False,
            )
        os.replace(tmp, self._path)  # 原子替换，避免写一半被读到

    def upsert_document(self, **kwargs) -> int:
        """写后立即落盘（参数透传给内存版），返回写入块数。"""
        n = super().upsert_document(**kwargs)
        self._flush()
        return n

    def delete_document(self, doc_id: int) -> None:
        """删除后立即落盘。"""
        super().delete_document(doc_id)
        self._flush()


# 进程级单例 + 测试覆盖（与 embedding/vector_store 同一模式）
_index: InMemoryKeywordIndex | None = None


def get_keyword_index() -> InMemoryKeywordIndex:
    """进程级单例（与 get_vector_store 同一模式）；默认用 JSON 落盘版。"""
    global _index
    if _index is None:
        from app.core.config import settings

        _index = PersistentKeywordIndex(settings.keyword_index_path)
    return _index


def override_keyword_index(index: InMemoryKeywordIndex | None) -> None:
    """测试注入替身（传 None 恢复默认惰性加载）。"""
    global _index
    _index = index
