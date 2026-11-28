"""第 11 周：pgvector 版向量库（**骨架**，不连真实 PostgreSQL）。

为什么要先做骨架：W12 才换 `pgvector/pgvector:pg18` 镜像、才有真库可做召回 A/B
回归。W11 把「可切换、可离线验证」的部分先落地，这样 W12 只差接一个执行器 +
跑 eval，不必在部署周同时改检索链路。范围按用户拍板：
**配置开关 + 新实现 + DDL/搬迁脚本 + 离线单测；真实 PG 验证留 W12。**

分层与 Chroma 版完全对称，都满足 `vector_store.VectorStore` Protocol：
`rag_service.py` / `ingest_service.py` 一行都不用改，`get_vector_store()` 按开关挑实现。

关键设计——**同步 SQL 执行器可注入**：
现有 Protocol 的三个方法都是同步的（Chroma 客户端是同步库），而项目数据库栈是
asyncpg + SQLAlchemy async。为了让「SQL 生成 / 属主过滤 / 结果映射」能在没有真库
的情况下被单测钉住，这里把最后一步「执行 SQL」抽成 `SqlExecutor`。W12 接真库时
二选一（见 README 债务表）：
  1. 加 psycopg 同步驱动，把 executor 放进 `asyncio.to_thread` 避免堵事件循环；
  2. 把 `VectorStore` Protocol 整体升级成 async，全链路改 await（改动面大）。
无论哪种，**SQL 与业务语义都在本文件，不需要重写**。

不依赖 `pgvector` Python 包：向量用 pgvector 的文本字面量 `'[0.1,0.2,...]'`
经 `CAST(:embedding AS vector)` 传入，零新增依赖。
"""

from __future__ import annotations

import math
import re
from typing import Any, Protocol

from app.services.vector_store import ChunkHit

# 与 vector_store._PATH_SEP 保持一致：Chroma metadata 只收标量，pgvector 也用
# 字符串列存路径，读出来再拆回 list[str]，让 ChunkHit 的 shape 在两个后端间一致。
PATH_SEP = " > "

_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class SqlExecutor(Protocol):
    """同步 SQL 执行器（≈ 前端的 adapter 接口）。

    params 为 None / dict 时执行单条；为 list[dict] 时按 executemany 批量执行。
    返回值统一是 `list[dict]` 行（写操作返回空列表）。W11 的离线测试注入假实现，
    W12 再注入真实 PostgreSQL 执行器。
    """

    def execute(
        self, sql: str, params: dict[str, Any] | list[dict[str, Any]] | None = None
    ) -> list[dict[str, Any]]:
        ...


class PgVectorStore:
    """pgvector 版向量库：一条子块一行，靠 `<=>` 余弦距离做 ANN。

    - 属主隔离是 **SQL 层硬约束**：search 恒带 `WHERE owner_id = :owner_id`，
      和关系库 `WHERE owner_id` 同一根 IDOR 防线，不是靠调用方自觉传参。
    - 幂等重灌：先按 doc_id 删光旧块再批量插入（与 Chroma 版同语义）。
    - 维度校验在写入前做，防止换 embedding 模型后新旧向量混进同一张表。
    """

    def __init__(
        self,
        executor: SqlExecutor,
        *,
        table: str = "document_chunks",
        dimensions: int = 512,
    ) -> None:
        # 表名来自配置而非用户输入，但仍校验标识符，避免配置写错时拼出注入 SQL
        if not _IDENTIFIER.fullmatch(table):
            raise ValueError(f"非法的 pgvector 表名：{table!r}")
        if dimensions <= 0:
            raise ValueError("pgvector 维度必须为正整数")
        self._executor = executor
        self._table = table
        self._dimensions = dimensions

    def _literal(self, embedding: list[float]) -> str:
        """把 Python 向量转成 pgvector 文本字面量，顺手做维度与有限性校验。"""
        if len(embedding) != self._dimensions:
            raise ValueError(
                f"向量维度 {len(embedding)} 与表定义 {self._dimensions} 不一致；"
                "换 embedding 模型必须重建表并全量 reindex"
            )
        parts: list[str] = []
        for value in embedding:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError("向量含 NaN / Inf，拒绝写入向量库")
            parts.append(repr(number))
        return "[" + ",".join(parts) + "]"

    @staticmethod
    def _row_metadata(metadatas: list[dict] | None, idx: int) -> dict[str, Any]:
        """把 W7 的溯源 metadata 摊平成标量列（section_path 拼成字符串）。"""
        extra = metadatas[idx] if metadatas else None
        if not extra:
            return {"section": None, "section_path": None, "char_start": None}
        path = extra.get("section_path")
        # 正常链路里 path 是 list[str]；Chroma→pgvector 搬迁时拿到的是已被
        # _build_metadata 拍平的字符串，这里两种都接住，避免逐字符 join。
        joined = path if isinstance(path, str) else PATH_SEP.join(path) if path else None
        return {
            "section": extra.get("section"),
            "section_path": joined,
            "char_start": extra.get("char_start"),
        }

    def upsert_document(
        self,
        *,
        doc_id: int,
        owner_id: int,
        chunks: list[str],
        embeddings: list[list[float]],
        metadatas: list[dict] | None = None,
    ) -> int:
        """幂等重灌一个文档的全部子块，返回写入块数。"""
        if len(chunks) != len(embeddings):
            raise ValueError("chunks 和 embeddings 数量必须一致")
        if metadatas is not None and len(metadatas) != len(chunks):
            raise ValueError("metadatas 和 chunks 数量必须一致")

        # **所有校验必须先于 DELETE**：先删后插的写入顺序下，若等构造行时才校验
        # 维度 / NaN，一条坏向量就会让旧块被删光却没写回新块，等于静默丢索引。
        # 离线单测 test_upsert_validates_shapes_dimensions_and_finite_values 钉住这点。
        literals = [self._literal(embedding) for embedding in embeddings]

        # 先删后插：重新索引 / 编辑正文后不残留旧块（与 Chroma 版行为一致）
        self._executor.execute(
            f"DELETE FROM {self._table} WHERE doc_id = :doc_id", {"doc_id": doc_id}
        )
        if not chunks:
            return 0

        rows: list[dict[str, Any]] = []
        for idx, (text, literal) in enumerate(zip(chunks, literals, strict=True)):
            row: dict[str, Any] = {
                "doc_id": doc_id,
                "owner_id": owner_id,
                "chunk_idx": idx,
                "text": text,
                "embedding": literal,
            }
            row.update(self._row_metadata(metadatas, idx))
            rows.append(row)

        self._executor.execute(
            f"""INSERT INTO {self._table}
                (doc_id, owner_id, chunk_idx, text, section, section_path, char_start, embedding)
                VALUES
                (:doc_id, :owner_id, :chunk_idx, :text, :section, :section_path,
                 :char_start, CAST(:embedding AS vector))""",
            rows,
        )
        return len(chunks)

    def delete_document(self, doc_id: int) -> None:
        """删除该文档全部子块（文档被删时调用，防孤儿数据被召回）。"""
        self._executor.execute(
            f"DELETE FROM {self._table} WHERE doc_id = :doc_id", {"doc_id": doc_id}
        )

    def search(
        self,
        *,
        query_embedding: list[float],
        owner_id: int,
        top_k: int = 4,
    ) -> list[ChunkHit]:
        """余弦近邻检索；owner 过滤写在 SQL 里，`<=>` 走 HNSW 索引。"""
        if top_k <= 0:
            return []
        literal = self._literal(query_embedding)
        rows = self._executor.execute(
            f"""SELECT doc_id, chunk_idx, text, section, section_path, char_start,
                       embedding <=> CAST(:query_embedding AS vector) AS distance
                FROM {self._table}
                WHERE owner_id = :owner_id
                ORDER BY distance
                LIMIT :top_k""",
            {"query_embedding": literal, "owner_id": owner_id, "top_k": top_k},
        )
        hits: list[ChunkHit] = []
        for row in rows:
            path = row.get("section_path")
            hits.append(
                ChunkHit(
                    doc_id=int(row["doc_id"]),
                    chunk_idx=int(row["chunk_idx"]),
                    text=str(row["text"]),
                    distance=float(row["distance"]),
                    section=row.get("section"),
                    section_path=path.split(PATH_SEP) if isinstance(path, str) else None,
                    char_start=row.get("char_start"),
                )
            )
        # 与 Chroma 版一致：即便底层不保证顺序，也按距离升序返回
        hits.sort(key=lambda h: h.distance)
        return hits


def build_pgvector_store(executor: SqlExecutor | None = None) -> PgVectorStore:
    """按 settings 构造 pgvector 实现。

    W11 阶段没有真实同步 PG 执行器，所以不传 executor 时**明确报错**，而不是
    静默退化成 Chroma：后者会让 W12 误以为迁移已经生效。真库执行器在 W12
    容器化时接入（DDL 见 scripts/week11_pgvector_schema.sql）。
    """
    from app.core.config import settings

    if executor is None:
        raise RuntimeError(
            "APP_VECTOR_BACKEND=pgvector 需要真实 PostgreSQL 执行器；"
            "W11 仅交付骨架，W12 换 pgvector 镜像后接入 "
            "(见 scripts/week11_pgvector_schema.sql 与 README 债务表)"
        )
    return PgVectorStore(
        executor,
        table=settings.pgvector_table,
        dimensions=settings.pgvector_dimensions,
    )
