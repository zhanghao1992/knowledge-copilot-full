"""第 7 周 · 追问改写对照实验（需要真实 LLM key）。

eval_rag.py 只跑纯检索（秒级、零成本），其中追问型问题缺少上文、
两路都召回不到正确小节——这正是 query rewrite 要解决的问题。
本脚本对 evals/rag_qa.jsonl 里 type=followup 的 case：

    原问题直检  → Recall@4（预期 0）
    LLM 改写后检 → Recall@4（预期接近 1）

打印每条的改写结果与命中名次，用真实网络、只花几次极短请求（max_tokens=100）。

用法：
    uv run python -m scripts.eval_followup
"""

import asyncio
import json
import sys
from pathlib import Path

from app.services.chunking import structure_text
from app.services.embedding import LocalBGEEmbeddingClient
from app.services.keyword_index import InMemoryKeywordIndex
from app.services.llm import get_llm_client
from app.services.query_rewrite import LLMRewriter
from app.services.rag_service import (
    _keyword_hits_to_scored,
    _vector_hits_to_scored,
)
from app.services.vector_store import InMemoryVectorStore

ROOT = Path(__file__).resolve().parent.parent
CORPUS = ROOT / "evals/corpus"
TOP_K = 4


def load_followups() -> list[dict]:
    """读黄金问答集，只保留 type=followup（缺上文的追问）case。"""
    cases = [
        json.loads(line)
        for line in (ROOT / "evals/rag_qa.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    return [c for c in cases if c.get("type") == "followup"]


def build_indexes(embedder):
    """与 eval_rag.build_indexes 同款的内存双索引（owner_id=1）。"""
    store = InMemoryVectorStore()
    keyword = InMemoryKeywordIndex()
    doc_id = 0
    for path in sorted(CORPUS.glob("*")):
        if not path.is_file():
            continue
        doc_id += 1
        chunks = structure_text(path.read_text(encoding="utf-8"))
        texts = [c.text for c in chunks]
        store.upsert_document(
            doc_id=doc_id,
            owner_id=1,
            chunks=texts,
            embeddings=embedder.embed_texts(texts),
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


def hybrid_search(question: str, embedder, store, keyword, *, strict: bool = False) -> list:
    """复刻 rag_service.hybrid_retrieve 但显式传内存索引（脚本不启 FastAPI 单例）。

    strict=True 时跳过共识门控、BM25 用固定 3.0 阈值（用来演示「不做追问改写」
    的原始故障）；默认走与线上一致的「自适应阈值 + 共识门控」。
    """
    from app.core.config import settings
    from app.services.keyword_index import adaptive_min_score
    from app.services.retrieval import (
        consensus_gate,
        filter_keyword_hits,
        filter_vector_hits,
        reciprocal_rank_fusion,
    )

    emb = embedder.embed_texts([question])[0]
    v = _vector_hits_to_scored(
        filter_vector_hits(store.search(query_embedding=emb, owner_id=1, top_k=20))
    )
    if strict:
        floor = settings.keyword_min_score
    else:
        floor = adaptive_min_score(keyword.doc_count(1), settings.keyword_min_score)
    k = _keyword_hits_to_scored(
        filter_keyword_hits(keyword.search(query=question, owner_id=1, top_k=20), min_score=floor)
    )
    fused = reciprocal_rank_fusion(v, k)
    if strict:
        return fused
    return consensus_gate(fused, v, k, strong_keyword_score=settings.keyword_min_score)


def first_rank(results, expected_section: str) -> int | None:
    """正确小节第一次出现在前 TOP_K 个结果里的名次（从 1 起）；没出现返 None。"""
    for i, c in enumerate(results[:TOP_K], start=1):
        if c.section == expected_section:
            return i
    return None


def top_score(results, expected_section: str) -> float | None:
    """正确小节在融合结果里的最高分（自适应阈值下追问可能低分擦边，
    光看「是否命中」区分度不够，还要看改写把它从擦边拉到多靠前）。"""
    for c in results:
        if c.section == expected_section:
            return round(c.rrf_score, 5)
    return None


async def main() -> int:
    """对每条追问跑「改写前 vs 改写后」检索，逐条打印名次/RRF 分并汇总 Recall@4。"""
    cases = load_followups()
    if not cases:
        print("黄金问答集里没有 type=followup 的 case")
        return 1

    print(f"载入追问 case {len(cases)} 条，构建内存索引……")
    embedder = LocalBGEEmbeddingClient()
    store, keyword = build_indexes(embedder)
    llm = get_llm_client()
    rewriter = LLMRewriter(llm)

    base_hits = rewritten_hits = strict_hits = 0
    for case in cases:
        q, expected, history = case["question"], case["expected_section"], case["history"]
        # 线上口径（自适应阈值）
        base = hybrid_search(q, embedder, store, keyword)
        base_rank = first_rank(base, expected)
        # 固定 3.0 阈值口径：演示小语料 + 裸追问时的原始故障（BM25 一路被滤光）
        strict = hybrid_search(q, embedder, store, keyword, strict=True)
        strict_rank = first_rank(strict, expected)

        rewritten = await rewriter.rewrite(q, history)
        after = hybrid_search(rewritten, embedder, store, keyword, strict=True)
        after_rank = first_rank(after, expected)

        base_hits += base_rank is not None
        strict_hits += strict_rank is not None
        rewritten_hits += after_rank is not None
        print(f"\n追问：{q}（期望小节：{expected}）")
        print(f"  LLM 改写 → {rewritten}")
        base_s = top_score(base, expected)
        after_s = top_score(after, expected)
        print(f"  原问题·自适应阈值  名次：{base_rank or '未命中'}（RRF 分 {base_s}）")
        print(f"  原问题·固定3.0阈值 名次：{strict_rank or '未命中'}")
        print(f"  改写后·固定3.0阈值 名次：{after_rank or '未命中'}（RRF 分 {after_s}）")

    n = len(cases)
    print(f"\n== 追问改写对照 Recall@{TOP_K} ==")
    print(f"  原问题·自适应阈值：{base_hits}/{n} = {base_hits / n:.3f}（低分擦边）")
    print(f"  原问题·固定阈值  ：{strict_hits}/{n} = {strict_hits / n:.3f}（小库偏严）")
    print(f"  改写后·固定阈值  ：{rewritten_hits}/{n} = {rewritten_hits / n:.3f}（榜首）")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
