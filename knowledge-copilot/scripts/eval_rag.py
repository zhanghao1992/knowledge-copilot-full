"""第 7 周 RAG 评测脚本：用黄金问答集驱动「基线 → 单变量优化」对照。

用法（在项目根目录）：
    HF_ENDPOINT=https://hf-mirror.com uv run python -m scripts.eval_rag
    APP_RERANK_ENABLED=true HF_ENDPOINT=... uv run python -m scripts.eval_rag   # 开重排对照

对每个问题跑三种检索配置并打印 Recall@4 / MRR：
    1. vector      纯向量（W6 基线）
    2. hybrid      向量 + BM25 的 RRF 融合
    3. hybrid+rr   混合后再过 cross-encoder 重排（需 APP_RERANK_ENABLED=true）
追问型问题额外比较「原问题 vs 改写后问题」的召回；无答案型问题只检查是否两路皆空。

只测检索层：不调用问答 LLM，秒级跑完、零 token 成本。
"""

import json
import sys
from pathlib import Path

from app.eval.metrics import evaluate_retrieval
from app.services.chunking import structure_text
from app.services.keyword_index import InMemoryKeywordIndex
from app.services.retrieval import (
    filter_keyword_hits,
    filter_vector_hits,
    reciprocal_rank_fusion,
)
from app.services.vector_store import InMemoryVectorStore

ROOT = Path(__file__).resolve().parent.parent
EVALS = ROOT / "evals"
CORPUS = EVALS / "corpus"
QA_FILE = EVALS / "rag_qa.jsonl"
TOP_K = 4
RECALL_K = 20


def load_cases() -> list[dict]:
    return [
        json.loads(line)
        for line in QA_FILE.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def build_indexes(embedder):
    """把语料目录里的每份文档结构化切块，灌进内存版向量库和 BM25 索引。"""
    store = InMemoryVectorStore()
    keyword = InMemoryKeywordIndex()
    doc_id = 0
    for path in sorted(CORPUS.glob("*")):
        if not path.is_file():
            continue
        doc_id += 1
        text = path.read_text(encoding="utf-8")
        chunks = structure_text(text)
        texts = [c.text for c in chunks]
        embeddings = embedder.embed_texts(texts)
        store.upsert_document(
            doc_id=doc_id,
            owner_id=1,
            chunks=texts,
            embeddings=embeddings,
            metadatas=[
                {
                    "chunk_idx": c.chunk_idx,
                    "section": c.section,
                    "section_path": c.section_path,
                    "char_start": c.char_start,
                }
                for c in chunks
            ],
        )
        keyword.upsert_document(
            doc_id=doc_id,
            owner_id=1,
            chunks=texts,
            metadatas=[
                {"chunk_idx": c.chunk_idx, "section": c.section, "parent_text": c.parent_text}
                for c in chunks
            ],
        )
    return store, keyword


def make_retrievers(store, keyword, embedder, reranker=None):
    def vector_only(question: str):
        from app.services.rag_service import _vector_hits_to_scored

        emb = embedder.embed_texts([question])[0]
        # 口径必须与 hybrid 一致：两路都过各自的相关性门槛，
        # 否则弱相关结果（如未改写的追问）在基线里算命中、融合后被门槛滤掉，
        # 会制造出「混合检索反而变差」的假象。
        return _vector_hits_to_scored(
            filter_vector_hits(store.search(query_embedding=emb, owner_id=1, top_k=RECALL_K))
        )

    def _fused(question: str):
        """两路召回 → 门槛 → RRF，返回 (融合结果, 向量命中, 关键词命中)。"""
        from app.core.config import settings
        from app.services.keyword_index import adaptive_min_score
        from app.services.rag_service import (
            _keyword_hits_to_scored,
            _vector_hits_to_scored,
        )

        emb = embedder.embed_texts([question])[0]
        v = _vector_hits_to_scored(
            filter_vector_hits(store.search(query_embedding=emb, owner_id=1, top_k=RECALL_K))
        )
        floor = adaptive_min_score(keyword.doc_count(1), settings.keyword_min_score)
        k = _keyword_hits_to_scored(
            filter_keyword_hits(
                keyword.search(query=question, owner_id=1, top_k=RECALL_K), min_score=floor
            )
        )
        return reciprocal_rank_fusion(v, k), v, k

    def hybrid(question: str):
        # 与线上 hybrid_retrieve 完全同口径：融合后过共识门控
        from app.core.config import settings
        from app.services.retrieval import consensus_gate

        fused, v, k = _fused(question)
        return consensus_gate(fused, v, k, strong_keyword_score=settings.keyword_min_score)

    def hybrid_reranked(question: str):
        # 与线上一致：先门控（拒答短路 + 共识），再在小池子上 cross-encoder 重排
        if reranker is None:
            return []
        return reranker.rerank(question, hybrid(question))

    return {"vector": vector_only, "hybrid": hybrid, "hybrid+rerank": hybrid_reranked}


def section_from_scored(item):
    return item.section


def main() -> int:
    from app.core.config import settings
    from app.services.embedding import LocalBGEEmbeddingClient
    from app.services.rerank import LocalCrossEncoderReranker

    cases = load_cases()
    answerable = [c for c in cases if c.get("expected_section")]
    # 追问型问题缺少上文时直检必然差（要靠 query rewrite，见 eval_followup.py），
    # 不参与检索基线指标，否则会把所有配置都拉低相同幅度、掩盖配置间的真实差异。
    standalone = [c for c in answerable if c.get("type") != "followup"]
    followups = [c for c in answerable if c.get("type") == "followup"]
    unanswerable = [c for c in cases if not c.get("expected_section")]

    print(
        f"载入黄金问答 {len(cases)} 条（独立可答 {len(standalone)} / "
        f"追问 {len(followups)} / 无答案 {len(unanswerable)}）"
    )
    embedder = LocalBGEEmbeddingClient()
    store, keyword = build_indexes(embedder)

    reranker = LocalCrossEncoderReranker(settings.rerank_model) if settings.rerank_enabled else None
    retrievers = make_retrievers(store, keyword, embedder, reranker)

    print("\n== 检索层指标（top_k=4，命中粒度=小节，不含追问）==")
    rows = []
    for name, fn in retrievers.items():
        if name == "hybrid+rerank" and reranker is None:
            rows.append(
                {
                    "config": name,
                    "n": "-",
                    "recall@4": "(未启用)",
                    "mrr": "APP_RERANK_ENABLED=true",
                }
            )
            continue
        m = evaluate_retrieval(standalone, fn, k=TOP_K, section_of=section_from_scored)
        row = {"config": name, **m.as_row(TOP_K)}
        rows.append(row)
    for row in rows:
        print(f"  {row['config']:<14} n={row['n']}  Recall@4={row['recall@4']}  MRR={row['mrr']}")

    # 精确编号类问题单独看（这是混合检索的主战场）
    exact = [c for c in standalone if c.get("type") == "exact_code"]
    print(f"\n== 精确编号/型号类（{len(exact)} 条）Recall@4 ==")
    for name, fn in retrievers.items():
        if name == "hybrid+rerank" and reranker is None:
            continue
        m = evaluate_retrieval(exact, fn, k=TOP_K, section_of=section_from_scored)
        print(f"  {name:<14} {m.hit_rate:.3f}")

    # 无答案型：三路检索都应命中 0 块（否则模型容易被噪声诱导硬编）
    print("\n== 无答案型问题的空召回检查 ==")
    for c in unanswerable:
        hits = retrievers["hybrid"](c["question"])
        flag = "OK 空" if not hits else f"⚠️ 有 {len(hits)} 块噪声"
        print(f"  [{flag}] {c['question']}")

    # 追问型：改写前 vs 改写后的召回对比（需要 LLM，默认只打印原问题结果）
    if followups:
        print(f"\n== 追问型（{len(followups)} 条）原问题直检 Recall@4 ==")
        m = evaluate_retrieval(
            followups, retrievers["hybrid"], k=TOP_K, section_of=section_from_scored
        )
        print(f"  hybrid(未改写): {m.hit_rate:.3f}  MRR={m.mrr:.3f}")
        print("  （改写后的对照由 scripts/eval_followup.py 调真实 LLM 跑）")

    (EVALS / "last_retrieval_metrics.json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("\n指标已写入 evals/last_retrieval_metrics.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
