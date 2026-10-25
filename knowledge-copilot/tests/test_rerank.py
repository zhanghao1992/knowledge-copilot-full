"""第 7 周：重排（rerank）测试。

重排是两阶段检索的第二阶段：粗召回（向量+BM25 融合）快但浅，
cross-encoder 把问题和候选块拼在一起打分、慢但准，只对十几条候选做。
测试不下载模型：用按关键词打分的 FakeReranker 验证「重排能把正确片段
从融合名次第 7 顶到第 1，进而进 top-4 上下文」这个最关键的行为。
"""

import pytest

from app.main import app
from app.services.rerank import get_reranker
from app.services.retrieval import ScoredChunk
from tests.test_auth import auth_header


class FakeReranker:
    """按候选是否包含 keyword 打分的假重排器（模拟 cross-encoder 相关度）。"""

    def __init__(self, keyword: str) -> None:
        self.keyword = keyword
        self.calls = 0

    def rerank(self, question: str, candidates: list[ScoredChunk]) -> list[ScoredChunk]:
        self.calls += 1
        for c in candidates:
            c.rerank_score = 1.0 if self.keyword in c.text else -10.0
        # 稳定排序：重排分相同时保留原 RRF 名次
        indexed = list(enumerate(candidates))
        indexed.sort(key=lambda x: (x[1].rerank_score, -x[0]), reverse=True)
        return [c for _, c in indexed]


def _make_scored(doc_id, chunk_idx, text):
    return ScoredChunk(doc_id=doc_id, chunk_idx=chunk_idx, text=text, rrf_score=0.01)


def test_rerank_promotes_relevant_chunk_to_top():
    candidates = [_make_scored(1, i, f"无关内容第 {i} 段") for i in range(6)]
    candidates.append(_make_scored(2, 0, "错误码 E5023 网关超时的正确片段"))
    rr = FakeReranker("E5023")
    ranked = rr.rerank("E5023 是什么", candidates)
    assert ranked[0].doc_id == 2
    assert ranked[0].rerank_score == 1.0


def test_rerank_empty_candidates_returns_empty():
    assert FakeReranker("x").rerank("q", []) == []


MD_EARLY_NOISE = "# 第一章\n" + "一堆与错误码无关的背景介绍内容。" * 30
MD_CODE = "# 错误码表\n错误码 E5023 表示网关超时，请稍后重试。"


@pytest.fixture
def rerank_llm(fake_llm):
    """开启重排（依赖覆盖注入假 reranker，不加载 cross-encoder 模型）。"""
    client, llm = fake_llm
    fake_rr = FakeReranker("E5023")
    app.dependency_overrides[get_reranker] = lambda: fake_rr
    yield client, llm, fake_rr
    app.dependency_overrides.pop(get_reranker, None)


def test_ask_uses_reranker_when_enabled(rerank_llm):
    client, llm, fake_rr = rerank_llm
    headers = auth_header(client, email="a@x.com")
    # 先造一大段「字符上更近」的噪声文档，再放含精确码的短节
    client.post("/api/v1/documents", headers=headers,
                json={"title": "背景", "content": MD_EARLY_NOISE})
    client.post("/api/v1/documents", headers=headers,
                json={"title": "码表", "content": MD_CODE})

    r = client.post("/api/v1/rag/ask", headers=headers,
                    json={"question": "错误码 E5023 是什么意思"})
    assert r.status_code == 200
    assert fake_rr.calls == 1
    # 重排后正确片段进入 top 父块上下文
    assert "E5023" in llm.calls[-1][0]["content"]
    # sources 里它排在第 1
    assert "E5023" in r.json()["sources"][0]["snippet"]
