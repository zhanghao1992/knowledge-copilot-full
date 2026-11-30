"""第 11 周：Chroma → pgvector 数据搬迁（**W11 只交付脚本，不连真实 PG**）。

用法（在 knowledge-copilot/ 目录下）：
    # 只统计，读本地 Chroma、不碰 PostgreSQL
    uv run python -m scripts.week11_pgvector_migrate --dry-run
    # W12 接真库执行器后才会真正写入；W11 阶段会给出明确提示并退出码 2
    uv run python -m scripts.week11_pgvector_migrate --apply

为什么不用 Alembic：测试库是 SQLite，`Base.metadata.create_all` 不认识
`vector(512)` 类型；pgvector 的 DDL 必须只在 PostgreSQL 上单独执行，见
`scripts/week11_pgvector_schema.sql`。把迁移塞进 Alembic 链会直接弄坏 206 个离线测试。

W12 接真库时只需补两处：
  1. 起 `pgvector/pgvector:pg18` 容器并执行 schema.sql；
  2. 实现 `SqlExecutor`（psycopg 同步驱动 + asyncio.to_thread，或把
     VectorStore Protocol 升级成 async），在 --apply 分支注入后调 apply_migration。
本文件的分组、排序、幂等重灌逻辑与具体驱动无关，不需要改写。
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.services.pgvector_store import PgVectorStore, SqlExecutor

COLLECTION = "doc_chunks"


def normalize_payload(raw: dict[str, Any]) -> tuple[list, list, list]:
    """把 Chroma `collection.get()` 的返回值统一成三个 list。

    embeddings 是 numpy ndarray，**不能写 `x or []`**：多元素数组的真值判断会抛
    `ValueError: The truth value of an array ... is ambiguous`（dry-run 实测踩到）。
    抽成纯函数是为了这条回归能被离线单测钉住，不必真开 Chroma。
    """

    def as_list(value: Any) -> list:
        return list(value) if value is not None else []

    return (
        as_list(raw.get("documents")),
        as_list(raw.get("metadatas")),
        as_list(raw.get("embeddings")),
    )


def read_chroma_groups(path: str) -> dict[int, dict[str, Any]]:
    """从本地 Chroma 读出全部子块，按 doc_id 分组并按 chunk_idx 排序。

    返回 {doc_id: {owner_id, rows: [{chunk_idx, text, meta, embedding}]}}。
    纯读操作；Chroma 的 embeddings 常是 numpy 数组，统一转成 list[float]。
    """
    import chromadb

    client = chromadb.PersistentClient(path=path)
    # 只读源库：搬迁脚本不该用 get_or_create_collection（collection 不存在时会
    # 凭空建一个空的，改了源）。各版本 chromadb 的「不存在」异常类型不一，统一包一层。
    try:
        collection = client.get_collection(COLLECTION)
    except Exception as exc:  # noqa: BLE001 chromadb 抛 NotFoundError / ValueError 不定
        raise RuntimeError(f"Chroma 里没有 {COLLECTION} collection，没有数据可搬迁") from exc
    raw = collection.get(include=["documents", "embeddings", "metadatas"])
    documents, metadatas, vectors = normalize_payload(raw)

    groups: dict[int, dict[str, Any]] = {}
    for text, meta, vector in zip(documents, metadatas, vectors, strict=True):
        doc_id = int(meta["doc_id"])
        group = groups.setdefault(
            doc_id, {"owner_id": int(meta["owner_id"]), "rows": []}
        )
        embedding = vector.tolist() if hasattr(vector, "tolist") else list(vector)
        group["rows"].append(
            {
                "chunk_idx": int(meta["chunk_idx"]),
                "text": text,
                "meta": meta,  # section_path 已是拍平字符串，PgVectorStore 会兼容
                "embedding": embedding,
            }
        )
    for group in groups.values():
        group["rows"].sort(key=lambda row: row["chunk_idx"])
    return groups


def apply_migration(groups: dict[int, dict[str, Any]], executor: SqlExecutor) -> int:
    """把分组后的子块写进 pgvector，返回写入总块数（可被离线假执行器验证）。"""
    store = PgVectorStore(
        executor,
        table=settings.pgvector_table,
        dimensions=settings.pgvector_dimensions,
    )
    total = 0
    for doc_id, group in sorted(groups.items()):
        rows = group["rows"]
        total += store.upsert_document(
            doc_id=doc_id,
            owner_id=group["owner_id"],
            chunks=[row["text"] for row in rows],
            embeddings=[row["embedding"] for row in rows],
            metadatas=[row["meta"] for row in rows],
        )
    return total


def main() -> int:
    parser = argparse.ArgumentParser(description="Chroma → pgvector 数据搬迁")
    parser.add_argument("--chroma-path", default=settings.vector_db_path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="只统计，不写入（默认）")
    mode.add_argument("--apply", action="store_true", help="写入 pgvector（W12 才可用）")
    args = parser.parse_args()

    if not Path(args.chroma_path).exists():
        print(f"Chroma 目录不存在：{args.chroma_path}（没有数据可迁，无需执行）")
        return 0

    try:
        groups = read_chroma_groups(args.chroma_path)
    except RuntimeError as exc:
        print(exc)
        return 0
    chunk_count = sum(len(group["rows"]) for group in groups.values())
    print(
        f"Chroma 共 {len(groups)} 篇文档 / {chunk_count} 个子块，"
        f"目标表 {settings.pgvector_table}，维度 {settings.pgvector_dimensions}"
    )
    for doc_id, group in sorted(groups.items())[:5]:
        dims = {len(row["embedding"]) for row in group["rows"]}
        print(f"  doc_id={doc_id} owner_id={group['owner_id']} "
              f"chunks={len(group['rows'])} dims={sorted(dims)}")
    if len(groups) > 5:
        print(f"  ... 其余 {len(groups) - 5} 篇省略")

    if args.dry_run or not args.apply:
        print("dry-run 完成：未连接 PostgreSQL，也未写入任何数据。")
        return 0

    # W12：默认执行器（psycopg3）按 APP_DATABASE_URL 连装了 pgvector 的真库。
    # 连不上 / 没建表会在这里直接抛出，绝不静默假装迁移成功（课程 §3.5「静默降级」坑）。
    # 幂等：upsert_document 先按 doc_id 删除再插入，重复跑只是重灌。
    try:
        from app.services.pg_executor import PsycopgSqlExecutor

        # 显式构造真实执行器交给 apply_migration（它内部再包 PgVectorStore），
        # 不经过 build_pgvector_store 的二次包装，也不访问对象私有属性。
        executor = PsycopgSqlExecutor()
        written = apply_migration(groups, executor)
    except Exception as exc:  # noqa: BLE001 搬迁脚本：把任何驱动/SQL 错误转成 exit 2
        print(f"--apply 失败：{type(exc).__name__}: {exc}")
        return 2
    print(f"迁移完成：{len(groups)} 篇文档 / {written} 个子块已写入 pgvector。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
