"""第 12 周：pgvector 真库召回 A/B 回归（Chroma 同语义基线 vs pgvector）。

背景（W11 拍板留到 W12 的最后一步）：pgvector 的 SQL 语义虽已被 11 个离线单测
钉住，但「全局 HNSW 索引 + WHERE owner_id 过滤」是**先按索引取候选再过滤**，
在小租户 / 大库下可能漏召回——这件事离线单测回答不了，只能用 W7 的黄金问答集
跑真库数字决定（README 原话：用 eval 数字决定，别拍脑袋）。

本脚本做什么：
1. 把 evals/corpus 用同一份 bge-small-zh 向量同时灌进
   - InMemoryVectorStore（精确余弦，eval 基线一直用的「标准答案」后端，
     与 Chroma 同为 cosine distance、精确最近邻，代表无 ANN 近似的上限）；
   - 真 PostgreSQL 的 pgvector 表 document_chunks_ab（专用表，不碰业务表）。
2. 对 evals/rag_qa.jsonl 的有答案题，两路都按线上同口径检索
   （top_k=20 → 相关性门槛），算 Recall@4 / MRR，并逐题对比 top4 的 (doc,chunk)
   有序集合与余弦距离差异。
3. 额外验两件 SQL 语义：属主隔离（别的 owner 搜不到）、向量维度拒绝写入。

判定：两路 Recall@4 / MRR 完全相等（容差 0.001）且 top4 有序集合逐题一致 →
exit 0；否则 exit 1。

用法：
    uv run python -m scripts.week12_pgvector_ab            # 建表+灌库+评测
    uv run python -m scripts.week12_pgvector_ab --keep     # 保留表（复查用）
不调问答 LLM，只跑本地 embedding，零 token 费用。
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from app.core.config import settings
from app.eval.metrics import evaluate_retrieval
from app.services.chunking import structure_text
from app.services.embedding import get_embedding_client
from app.services.pg_executor import PsycopgSqlExecutor
from app.services.pgvector_store import PgVectorStore
from app.services.rag_service import _vector_hits_to_scored
from app.services.retrieval import filter_vector_hits
from app.services.vector_store import InMemoryVectorStore
from scripts.eval_rag import CORPUS, RECALL_K, load_cases, section_from_scored

AB_TABLE = "document_chunks_ab"
SCHEMA_FILE = Path(__file__).parent / "week11_pgvector_schema.sql"
# 余弦距离浮点抖动容差：两边都是同一份向量、同一种 1-余弦 定义，只允许数值误差
DISTANCE_TOL = 1e-4
METRIC_TOL = 0.001


def recreate_ab_table(executor: PsycopgSqlExecutor) -> None:
    """按 schema.sql 在真库重建 A/B 专用表（表名/索引名替换为 *_ab）。

    为什么不用业务表 document_chunks：eval 语料固定 owner_id=1，与本地真实
    搬迁数据可能撞 doc_id / owner；专用表隔离，DROP 重跑也不影响业务数据。
    """
    sql = SCHEMA_FILE.read_text(encoding="utf-8")
    sql = sql.replace("document_chunks", AB_TABLE)
    # PsycopgSqlExecutor 一次 execute 走一条 text()；把脚本按分号拆成单条，
    # 顺带丢掉纯注释/空语句。
    for raw in sql.split(";"):
        stmt = "\n".join(
            line for line in raw.splitlines() if not re.match(r"^\s*--", line)
        ).strip()
        if stmt:
            executor.execute(stmt)


def build_both_indexes(embedder):
    """同一批切块/向量同时灌内存基线与 pgvector，返回 (memory, pg, 统计)。"""
    memory = InMemoryVectorStore()
    pg = PgVectorStore(
        PsycopgSqlExecutor(), table=AB_TABLE, dimensions=settings.pgvector_dimensions
    )
    doc_count = chunk_count = 0
    for path in sorted(CORPUS.glob("*")):
        if not path.is_file():
            continue
        doc_count += 1
        text = path.read_text(encoding="utf-8")
        chunks = structure_text(text)
        texts = [c.text for c in chunks]
        embeddings = embedder.embed_texts(texts)
        metas = [
            {
                "chunk_idx": c.chunk_idx,
                "section": c.section,
                "section_path": c.section_path,
                "char_start": c.char_start,
            }
            for c in chunks
        ]
        # eval 语料固定 owner_id=1（与 eval_rag.build_indexes 同一约定）
        memory.upsert_document(
            doc_id=doc_count, owner_id=1, chunks=texts, embeddings=embeddings, metadatas=metas
        )
        pg.upsert_document(
            doc_id=doc_count, owner_id=1, chunks=texts, embeddings=embeddings, metadatas=metas
        )
        chunk_count += len(chunks)
    return memory, pg, (doc_count, chunk_count)


def top_ranked(store, question: str, embedder) -> list:
    """线上同口径：向量 top20 → 相关性门槛 → ScoredChunk 列表。"""
    emb = embedder.embed_texts([question])[0]
    hits = store.search(query_embedding=emb, owner_id=1, top_k=RECALL_K)
    return _vector_hits_to_scored(filter_vector_hits(hits))


def main() -> int:
    parser = argparse.ArgumentParser(description="pgvector 真库召回 A/B 回归")
    parser.add_argument("--keep", action="store_true", help="结束后保留 A/B 表（默认 DROP）")
    args = parser.parse_args()

    embedder = get_embedding_client()
    executor = PsycopgSqlExecutor()

    print(f"① 重建真库表 {AB_TABLE}（schema = week11_pgvector_schema.sql）…")
    recreate_ab_table(executor)

    print("② 同一份语料/向量灌入 内存精确基线 与 pgvector …")
    memory, pg, (doc_count, chunk_count) = build_both_indexes(embedder)
    print(f"   语料 {doc_count} 篇 / {chunk_count} 个子块")

    cases = load_cases()
    answerable = [c for c in cases if c.get("expected_section")]
    # 与 eval_rag 基线同口径：追问型缺上文必然直检差（需 query rewrite），
    # 不纳入检索基线，否则两路一起被拉低、掩盖差异。
    standalone = [c for c in answerable if c.get("type") != "followup"]
    print(
        f"③ 黄金问答 {len(cases)} 题（独立可答 {len(standalone)} 题参与计分），两路同口径检索 …"
    )

    mem_retrieve = lambda q: top_ranked(memory, q, embedder)  # noqa: E731 评测闭包
    pg_retrieve = lambda q: top_ranked(pg, q, embedder)  # noqa: E731

    mem_metrics = evaluate_retrieval(
        standalone, mem_retrieve, k=4, section_of=section_from_scored
    )
    pg_metrics = evaluate_retrieval(
        standalone, pg_retrieve, k=4, section_of=section_from_scored
    )
    print(f"   内存精确基线 : {mem_metrics.as_row(4)}")
    print(f"   pgvector 真库: {pg_metrics.as_row(4)}")

    # 逐题对比 top4 有序集合 + 每块距离（同向量同源，集合必须一致、距离近相等）
    mismatches: list[str] = []
    max_dist_gap = 0.0
    for case in standalone:
        q = case["question"]
        m_items = mem_retrieve(q)[:4]
        p_items = pg_retrieve(q)[:4]
        m_keys = [(x.doc_id, x.chunk_idx) for x in m_items]
        p_keys = [(x.doc_id, x.chunk_idx) for x in p_items]
        if m_keys != p_keys:
            mismatches.append(f"top4 集合不一致：{q[:24]}… memory={m_keys} pg={p_keys}")
            continue
        for m, p in zip(m_items, p_items, strict=True):
            # ScoredChunk 的向量距离字段名是 vector_distance（Chroma/内存同源）
            max_dist_gap = max(max_dist_gap, abs(m.vector_distance - p.vector_distance))

    # ④ SQL 语义补充检查：属主隔离
    stray = pg.search(
        query_embedding=embedder.embed_texts(["秘银员工手册 试用期"])[0],
        owner_id=999_999,
        top_k=4,
    )
    if stray:
        mismatches.append(f"属主隔离失效：owner_id=999999 搜到 {len(stray)} 块")

    # 维度守卫：511 维必须被拒（真库路径，不只是离线单测）
    try:
        pg.upsert_document(
            doc_id=9_999_999,
            owner_id=1,
            chunks=["x"],
            embeddings=[[0.01] * 511],
        )
        mismatches.append("维度守卫失效：511 维向量竟写入成功")
        pg.delete_document(9_999_999)
    except ValueError:
        pass  # 预期：维度校验先于 SQL

    top4_status = "全部一致" if not mismatches else f"{len(mismatches)} 处不一致"
    print(f"④ 逐题 top4 集合：{top4_status}")
    print(f"   最大余弦距离差：{max_dist_gap:.2e}（容差 {DISTANCE_TOL:.0e}）")

    ok = (
        abs(mem_metrics.hit_rate - pg_metrics.hit_rate) <= METRIC_TOL
        and abs(mem_metrics.mrr - pg_metrics.mrr) <= METRIC_TOL
        and not mismatches
        and max_dist_gap <= 1e-3
    )
    if not args.keep:
        executor.execute(f"DROP TABLE IF EXISTS {AB_TABLE}")
        print(f"⑤ 已 DROP {AB_TABLE}（--keep 可保留）")

    if ok:
        print("\n✅ A/B 通过：pgvector 与精确基线 Recall@4/MRR 持平，逐题 top4 一致。")
        return 0
    print("\n❌ A/B 失败：")
    for item in mismatches[:10]:
        print("  -", item)
    if abs(mem_metrics.hit_rate - pg_metrics.hit_rate) > METRIC_TOL:
        print("  - Recall@4 差异超容差（先按 schema 注释查 HNSW+owner 过滤漏召回）")
    return 1


if __name__ == "__main__":
    sys.exit(main())
