"""第 7 周 RAG 评测脚本：用黄金问答集驱动「基线 → 单变量优化」对照。

核心思想（week7 重点）：优化 RAG 不能靠「感觉变好了」，要先有一份带标准答案的
黄金问答集 evals/rag_qa.jsonl，每次只改一个变量，用同一批题、同一组指标量化对比，
这就是科学实验里的「单变量对照」，思路等同前端改性能时固定场景对比跑分。

用法（在项目根目录 knowledge-copilot/；用 -m 运行以保证包导入路径正确）：
    export UV_CACHE_DIR="$PWD/.uv-cache"
    HF_ENDPOINT=https://hf-mirror.com uv run python -m scripts.eval_rag
    APP_RERANK_ENABLED=true HF_ENDPOINT=https://hf-mirror.com \
        uv run python -m scripts.eval_rag   # 开重排对照（会下载 cross-encoder）
若不用 -m 也可：PYTHONPATH=. HF_ENDPOINT=... uv run python scripts/eval_rag.py

第 11 周进 CI 后新增三个开关（互不冲突）：
    uv run python -m scripts.eval_rag --update-baseline   # 人工确认数字后更新基线
    uv run python -m scripts.eval_rag --check-baseline    # 掉分/噪声超线 -> exit 1
    bash scripts/ci-local.sh                             # 本地一键复现 CI
结果按日期存档到 evals/reports/（本地产物，已 gitignore）；门禁零 LLM 调用。

对每个问题跑三种检索配置并打印 Recall@4 / MRR：
    1. vector       纯向量（W6 基线）
    2. hybrid       向量 + BM25 的 RRF 融合
    3. hybrid+rr    混合后再过 cross-encoder 重排（需 APP_RERANK_ENABLED=true）
追问型问题额外比较「原问题 vs 改写后问题」的召回；无答案型问题只检查是否两路皆空。

指标含义：Recall@4=正确小节是否出现在前 4 个结果里（命中率）；
MRR=正确结果第一次出现名次的倒数的平均（越靠前分越高，满分 1）。

只测检索层：不调用问答 LLM，秒级跑完、零 token 成本——这也是它能当
「每改一次代码就跑一遍」回归基准的原因。指标同时写入
evals/last_retrieval_metrics.json，方便和上一次结果直接 diff。

怎样算实验通过/有进步：hybrid 的 Recall@4 不低于 vector，
且在「精确编号类」子集上明显更高；无答案型问题全部显示「OK 空」。
"""

import argparse
import json
import sys
from datetime import date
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
# 第 11 周「eval 进 CI」：基线门禁 + 按日期存档报告。
# 只比检索层指标（不调 LLM、零费用）；阈值留 0.02 容差，避免浮点抖动刷红。
BASELINE = EVALS / "baseline_retrieval_metrics.json"
REPORTS = EVALS / "reports"
COMPARED_METRICS = ("recall@4", "mrr")
DEFAULT_TOLERANCE = 0.02


def load_cases() -> list[dict]:
    """逐行读取黄金问答集 rag_qa.jsonl（每行一个 JSON case），跳过空行。"""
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
    """构造三种检索配置（同名闭包，共享同一套语料/索引以保证只变一个变量）。

    返回 dict：vector（纯向量基线）、hybrid（双路 RRF 融合 + 共识门控）、
    hybrid+rerank（在融合小池上再过 cross-encoder）。每个闭包吃问题字符串、返回 ScoredChunk 列表。
    """

    def vector_only(question: str):
        """配置1：只走向量召回（W6 基线），但同样过相关性门槛以保证与 hybrid 口径一致。"""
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
        """配置2：双路 RRF 融合后再过共识门控（拒答短路 + 共识），与线上同口径。"""
        # 与线上 hybrid_retrieve 完全同口径：融合后过共识门控
        from app.core.config import settings
        from app.services.retrieval import consensus_gate

        fused, v, k = _fused(question)
        return consensus_gate(fused, v, k, strong_keyword_score=settings.keyword_min_score)

    def hybrid_reranked(question: str):
        """配置3：先 hybrid（含门控）拿到小池子，再用 cross-encoder 精排；未启用重排返空。"""
        # 与线上一致：先门控（拒答短路 + 共识），再在小池子上 cross-encoder 重排
        if reranker is None:
            return []
        return reranker.rerank(question, hybrid(question))

    return {"vector": vector_only, "hybrid": hybrid, "hybrid+rerank": hybrid_reranked}


def section_from_scored(item):
    """指标用的「命中粒度」提取器：评测以小节为单位判命中，而非整块文本。"""
    return item.section


def compare_with_baseline(rows, baseline, tolerance: float = DEFAULT_TOLERANCE) -> list[str]:
    """纯函数：本次指标 vs 基线，返回违规描述列表（空列表 = 门禁通过）。

    设计取舍：
    - 只比较基线里登记过的 config × 指标，新增配置不会让门禁意外变严；
    - 未启用 rerank 时该行是字符串「(未启用)」，跳过而不是当成 0 分；
    - 允许 tolerance 的下降，避免模型/分词库小版本抖动把 CI 刷红；
    - 本次缺某个配置或指标不可计分，一律算违规（防止「干脆不跑」蒙混过关）。
    """
    current = {row.get("config"): row for row in rows}
    violations: list[str] = []
    for base in baseline:
        config = base.get("config")
        row = current.get(config)
        if row is None:
            violations.append(f"缺少配置 {config} 的本次指标")
            continue
        for key in COMPARED_METRICS:
            expected, actual = base.get(key), row.get(key)
            if not isinstance(expected, (int, float)) or isinstance(expected, bool):
                continue  # 基线里是「(未启用)」这类占位，不参与门禁
            if not isinstance(actual, (int, float)) or isinstance(actual, bool):
                violations.append(f"{config}.{key} 本次不可计分：{actual!r}")
                continue
            if actual < expected - tolerance:
                violations.append(
                    f"{config}.{key} 掉分：{actual:.3f} < "
                    f"基线 {expected:.3f} − 容差 {tolerance:.3f}"
                )
    return violations


def write_report(rows, meta: dict) -> Path:
    """按日期把本次指标存档，方便事后 diff「改 prompt 前后」的数字。"""
    REPORTS.mkdir(parents=True, exist_ok=True)
    path = REPORTS / f"{date.today().isoformat()}.json"
    path.write_text(
        json.dumps({"date": date.today().isoformat(), "metrics": rows, **meta},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="RAG 检索层评测（不调用问答 LLM，零费用）")
    parser.add_argument("--check-baseline", action="store_true", help="掉分超容差则退出码 1")
    parser.add_argument("--update-baseline", action="store_true", help="把本次结果写成新基线")
    parser.add_argument("--tolerance", type=float, default=DEFAULT_TOLERANCE)
    parser.add_argument("--no-report", action="store_true", help="不写按日期存档的报告")
    return parser.parse_args(argv)


def main() -> int:
    """跑全部检索配置 × 各题型子集，打印指标表并把结果落盘供 diff，返回进程退出码。"""
    from app.core.config import settings
    from app.services.embedding import LocalBGEEmbeddingClient
    from app.services.rerank import LocalCrossEncoderReranker

    args = parse_args()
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
    noisy_cases: list[str] = []
    for c in unanswerable:
        hits = retrievers["hybrid"](c["question"])
        flag = "OK 空" if not hits else f"⚠️ 有 {len(hits)} 块噪声"
        if hits:
            noisy_cases.append(c["question"])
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

    if not args.no_report:
        report = write_report(
            rows,
            {
                "cases": len(cases),
                "standalone": len(standalone),
                "followups": len(followups),
                "unanswerable": len(unanswerable),
                "noisy_unanswerable": noisy_cases,
                "rerank_enabled": settings.rerank_enabled,
            },
        )
        print(f"报告已存档 {report.relative_to(ROOT)}")

    if args.update_baseline:
        BASELINE.write_text(
            json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"基线已更新 {BASELINE.relative_to(ROOT)}（提交前请人工确认数字）")

    if args.check_baseline:
        if not BASELINE.exists():
            print(f"❌ 缺少基线 {BASELINE.relative_to(ROOT)}，先跑一次 --update-baseline")
            return 2
        baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
        violations = compare_with_baseline(rows, baseline, args.tolerance)
        violations += [f"无答案型问题出现噪声召回：{q}" for q in noisy_cases]
        if violations:
            print(f"❌ eval 门禁未通过（{len(violations)} 项）：")
            for item in violations:
                print(f"   - {item}")
            return 1
        print(f"✅ eval 门禁通过（容差 {args.tolerance}，掉分与噪声均为 0）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
