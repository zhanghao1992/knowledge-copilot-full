"""向量库服务（第 6 周建，第 7 周扩结构化元数据）：Chroma 持久化 + 属主隔离 + 幂等重灌。

每个 chunk 存四样：id / embedding / document(原文) / metadata。
metadata 基础字段 {doc_id, owner_id, chunk_idx}，第 7 周起可选携带溯源信息
{section, section_path, char_start}。父块（整节原文）可能很长且 Chroma metadata
只收标量，所以父块不存这里，由 BM25 语料侧统一持有。

安全线：检索必须带 owner_id（和关系库 WHERE owner_id 同一根 IDOR 防线），
因此 owner_id 不作为可选参数，而是 search 的必填入参。
"""

from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class ChunkHit:
    """一次检索命中的片段（在线问答用）。"""

    doc_id: int
    chunk_idx: int
    text: str
    distance: float  # Chroma 返回的是 cosine distance：越小越相似（0=同向）
    # 第 7 周溯源元数据（旧数据没有时为 None）
    section: str | None = None
    section_path: list[str] | None = None
    char_start: int | None = None


class VectorStore(Protocol):
    """向量库的接口契约（≈ TS interface），Chroma 实现与内存假实现都满足它。

    一条记录四件套：id（doc_id-chunk_idx）、embedding（向量）、
    document（子块原文）、metadata（属主/溯源标量字段）。
    """

    def upsert_document(
        self,
        *,
        doc_id: int,
        owner_id: int,
        chunks: list[str],
        embeddings: list[list[float]],
        metadatas: list[dict] | None = None,
    ) -> int:
        """幂等写入一个文档的全部子块（先删旧块再插新块），返回写入块数。"""
        ...

    def delete_document(self, doc_id: int) -> None:
        """删除该文档的全部子块（文档被删时调用，防孤儿数据被召回）。"""
        ...

    def search(
        self,
        *,
        query_embedding: list[float],
        owner_id: int,
        top_k: int = 4,
    ) -> list[ChunkHit]:
        """在指定 owner 的子块内做近邻搜索，返回最相似的 top_k 个（按距离升序）。"""
        ...


# Chroma metadata 允许携带的溯源键（必须都是标量：str/int/float/bool）
_META_KEYS = ("section", "char_start")
# section_path 是 list[str]，Chroma metadata 不接受 list：序列化成分隔字符串
_PATH_SEP = " > "


def _build_metadata(
    doc_id: int, owner_id: int, idx: int, extra: dict | None
) -> dict[str, Any]:
    """拼单条子块的 metadata：基础隔离字段 + 可选溯源字段（写入前调用）。"""
    meta: dict[str, Any] = {"doc_id": doc_id, "owner_id": owner_id, "chunk_idx": idx}
    if extra:
        for key in _META_KEYS:
            if extra.get(key) is not None:
                meta[key] = extra[key]
        path = extra.get("section_path")
        if path:
            meta["section_path"] = _PATH_SEP.join(path)
    return meta


def _parse_metadata(meta: dict[str, Any]) -> dict[str, Any]:
    """把 Chroma 存回的扁平 metadata 还原成业务字段（section_path 拆回列表）。"""
    out: dict[str, Any] = {
        "section": meta.get("section"),
        "char_start": meta.get("char_start"),
    }
    path = meta.get("section_path")
    out["section_path"] = path.split(_PATH_SEP) if isinstance(path, str) else None
    return out


class ChromaVectorStore:
    """Chroma PersistentClient：嵌入式，像 SQLite 之于 Postgres，不用单独起服务。"""

    COLLECTION = "doc_chunks"

    def __init__(self, path: str) -> None:
        self._path = path
        self._collection = None  # 惰性初始化：测试 import 不碰磁盘

    def _coll(self):
        """惰性拿到 collection（首次访问才打开本地 Chroma、读磁盘索引）。"""
        if self._collection is None:
            import chromadb

            client = chromadb.PersistentClient(path=self._path)
            # hnsw:space=cosine：底层用 HNSW 图索引做 ANN（近似最近邻），
            # 不必和全库向量逐一算距离，也能在毫秒级找到最近的几个；
            # 距离度量选余弦距离 = 1 - 余弦相似度（向量已归一化时等价于点积比较）。
            self._collection = client.get_or_create_collection(
                self.COLLECTION,
                metadata={"hnsw:space": "cosine"},
            )
        return self._collection

    @staticmethod
    def _chunk_id(doc_id: int, idx: int) -> str:
        """子块主键：同一文档内序号唯一即可；文档级先删后插保证重灌幂等。"""
        return f"{doc_id}-{idx}"

    def upsert_document(
        self,
        *,
        doc_id: int,
        owner_id: int,
        chunks: list[str],
        embeddings: list[list[float]],
        metadatas: list[dict] | None = None,
    ) -> int:
        """Chroma 版幂等重灌：删除旧子块后批量写入新子块，并校验数组长度一致。"""
        if len(chunks) != len(embeddings):
            raise ValueError("chunks 和 embeddings 数量必须一致")
        if metadatas is not None and len(metadatas) != len(chunks):
            raise ValueError("metadatas 和 chunks 数量必须一致")
        coll = self._coll()
        # 幂等重灌：先按 metadata 删光该文档旧块（重新索引/更新内容后不残留）
        coll.delete(where={"doc_id": doc_id})
        if not chunks:
            return 0
        coll.add(
            ids=[self._chunk_id(doc_id, i) for i in range(len(chunks))],
            documents=chunks,
            embeddings=embeddings,
            metadatas=[
                _build_metadata(doc_id, owner_id, i, metadatas[i] if metadatas else None)
                for i in range(len(chunks))
            ],
        )
        return len(chunks)

    def delete_document(self, doc_id: int) -> None:
        """删除 Chroma 中该 doc_id 的所有子块。"""
        self._coll().delete(where={"doc_id": doc_id})

    def search(
        self,
        *,
        query_embedding: list[float],
        owner_id: int,
        top_k: int = 4,
    ) -> list[ChunkHit]:
        """余弦近邻检索；where={"owner_id": ...} 把越权访问挡在查询层。"""
        result = self._coll().query(
            query_embeddings=[query_embedding],
            n_results=top_k,
            where={"owner_id": owner_id},  # 属主隔离：绝不全库搜
        )
        ids_docs: list[list[str]] = result.get("documents", [[]])
        metas: list[list[dict[str, Any]]] = result.get("metadatas", [[]])
        dists: list[list[float]] = result.get("distances", [[]])
        docs = ids_docs[0] if ids_docs else []
        metas_row = metas[0] if metas else []
        dists_row = dists[0] if dists else []
        hits: list[ChunkHit] = []
        for text, meta, dist in zip(docs, metas_row, dists_row, strict=True):
            extra = _parse_metadata(meta)
            hits.append(
                ChunkHit(
                    doc_id=int(meta["doc_id"]),
                    chunk_idx=int(meta["chunk_idx"]),
                    text=text,
                    distance=float(dist),
                    section=extra["section"],
                    section_path=extra["section_path"],
                    char_start=extra["char_start"],
                )
            )
        # 保险：即便底层不保证顺序，也按 distance 升序（最相似在前）
        hits.sort(key=lambda h: h.distance)
        return hits


class InMemoryVectorStore:
    """测试替身：纯内存，不碰磁盘/不加载 Chroma。

    用点积当余弦近似（测试向量都已归一化，点积==余弦相似度）；
    Chroma 返回 distance（越小越像），这里也返回 1-similarity 保持同一语义。
    """

    def __init__(self) -> None:
        # doc_id -> {owner_id, chunks: list[(chunk_idx, text, embedding, extra_meta)]}
        self._docs: dict[int, dict[str, Any]] = {}

    # 以下三个方法与 ChromaVectorStore 同名同签名：测试里整段替换掉真实向量库，
    # service 层代码一行不用改（这就是面向 Protocol 抽象的好处，类似前端用
    # mock adapter 替换 axios 实例）。

    def upsert_document(
        self,
        *,
        doc_id: int,
        owner_id: int,
        chunks: list[str],
        embeddings: list[list[float]],
        metadatas: list[dict] | None = None,
    ) -> int:
        """内存版幂等重灌：用整个 doc_id 条目覆盖旧内容，记录属主、子块文本和向量。"""
        if len(chunks) != len(embeddings):
            raise ValueError("chunks 和 embeddings 数量必须一致")
        if metadatas is not None and len(metadatas) != len(chunks):
            raise ValueError("metadatas 和 chunks 数量必须一致")
        self._docs[doc_id] = {
            "owner_id": owner_id,
            "chunks": [
                (
                    idx,
                    text,
                    emb,
                    metadatas[idx] if metadatas else {},
                )
                for idx, (text, emb) in enumerate(
                    zip(chunks, embeddings, strict=True)
                )
            ],
        }
        return len(chunks)

    def delete_document(self, doc_id: int) -> None:
        """从内存索引移除该文档；文档不存在时静默成功。"""
        self._docs.pop(doc_id, None)

    def search(
        self,
        *,
        query_embedding: list[float],
        owner_id: int,
        top_k: int = 4,
    ) -> list[ChunkHit]:
        """内存版属主隔离近邻搜索：暴力计算归一化向量点积，再取距离最小的 top_k。"""
        scored: list[ChunkHit] = []
        for doc_id, data in self._docs.items():
            if data["owner_id"] != owner_id:
                continue
            for idx, text, emb, extra in data["chunks"]:
                # 暴力全量点积（真库由 HNSW 做 ANN）；向量已归一化，点积即余弦相似度
                sim = sum(a * b for a, b in zip(query_embedding, emb, strict=True))
                scored.append(
                    ChunkHit(
                        doc_id=doc_id,
                        chunk_idx=idx,
                        text=text,
                        distance=1.0 - sim,
                        section=extra.get("section"),
                        section_path=extra.get("section_path"),
                        char_start=extra.get("char_start"),
                    )
                )
        scored.sort(key=lambda h: h.distance)
        return scored[:top_k]


_store: VectorStore | None = None


def get_vector_store() -> VectorStore:
    """进程级单例；第 11 周起按 settings.vector_backend 挑选实现。

    默认 chroma：行为与 W6 以来完全一致。切到 pgvector 时委托
    `pgvector_store.build_pgvector_store()`；W11 尚未接真库执行器，会明确报错，
    绝不静默回退（静默回退会让 W12 以为迁移已生效）。
    """
    global _store
    if _store is None:
        from app.core.config import settings

        if settings.vector_backend == "pgvector":
            from app.services.pgvector_store import build_pgvector_store

            _store = build_pgvector_store()
        else:
            _store = ChromaVectorStore(settings.vector_db_path)
    return _store


def override_vector_store(store: VectorStore | None) -> None:
    """测试注入替身（传 None 恢复默认）。"""
    global _store
    _store = store
