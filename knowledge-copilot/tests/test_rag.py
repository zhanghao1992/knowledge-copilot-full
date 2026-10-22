"""第 6 周 RAG 链路测试：离线索引、在线检索增强、属主隔离、边界。

全部用 FakeEmbeddingClient + InMemoryVectorStore + FakeLLMClient，
不打网络、不加载 torch/Chroma（语义质量靠人工对照实验，见 WEEK6-NOTES）。
"""

import pytest

from tests.test_auth import auth_header

# 25 字 × 60 = 1500 字，按 500/50 滑窗切成 4 块（够 top_k=4）
LONG_TEXT = "秘银公司年假制度：入职满一年每年有十二天带薪年假。" * 60


def make_doc(client, headers, title="t", content="c"):
    return client.post(
        "/api/v1/documents",
        headers=headers,
        json={"title": title, "content": content},
    )


@pytest.fixture
def rag_llm(fake_llm):
    """client + 可检视 calls 的 FakeLLM（沿用 fake_llm 的登录态注入）。"""
    client, llm = fake_llm
    return client, llm


def test_document_created_is_indexed_and_status_ready(rag_llm):
    client, _ = rag_llm
    headers = auth_header(client, email="a@x.com")
    r = make_doc(client, headers, title="年假制度", content=LONG_TEXT)
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "ready"
    # 长文被切成多个块写进向量库
    assert len(client.vector_store._docs[body["id"]]["chunks"]) > 1


def test_empty_content_document_ready_with_zero_chunks(rag_llm):
    client, _ = rag_llm
    headers = auth_header(client, email="a@x.com")
    r = make_doc(client, headers, content="   ")
    assert r.status_code == 201
    assert r.json()["status"] == "ready"
    assert client.vector_store._docs[r.json()["id"]]["chunks"] == []


def test_ask_requires_auth(client):
    r = client.post("/api/v1/rag/ask", json={"question": "年假几天"})
    assert r.status_code == 401


def test_ask_retrieves_and_grounds_in_own_documents(rag_llm):
    client, llm = rag_llm
    headers = auth_header(client, email="a@x.com")
    make_doc(client, headers, title="年假制度", content=LONG_TEXT)

    r = client.post(
        "/api/v1/rag/ask", headers=headers, json={"question": "年假有几天？"}
    )
    assert r.status_code == 200
    body = r.json()
    assert body["hit_count"] == 4  # top_k=4
    assert body["sources"]
    assert body["sources"][0]["title"] == "年假制度"

    # 发给 LLM 的 system prompt 里必须真的带了检索片段（这就是"增强"）
    system_msg = llm.calls[-1][0]["content"]
    assert "参考片段" in system_msg
    assert "年假" in system_msg
    # 低温：RAG 要忠实
    assert llm.calls  # 至少调用一次


def test_ask_owner_isolation_cannot_see_other_users_chunks(rag_llm):
    """隔离实验：B 的文档块绝不能被 A 的检索命中。"""
    client, _ = rag_llm
    a = auth_header(client, email="a@x.com")
    b = auth_header(client, email="b@x.com")
    make_doc(client, b, title="B 的机密", content="黑曜石项目预算为一百万的机密预算文档")

    r = client.post("/api/v1/rag/ask", headers=a, json={"question": "项目预算是多少"})
    assert r.status_code == 200
    body = r.json()
    assert body["hit_count"] == 0
    assert body["sources"] == []
    assert body["answer"] == "根据现有资料无法回答"  # A 无文档：直接拒答，不调模型


def test_reindex_is_idempotent_after_content_patch(rag_llm):
    """改正文后重新索引：旧块先删后插，不残留、不翻倍。"""
    client, _ = rag_llm
    headers = auth_header(client, email="a@x.com")
    doc = make_doc(client, headers, content=LONG_TEXT).json()

    r = client.patch(
        f"/api/v1/documents/{doc['id']}",
        headers=headers,
        json={"content": "完全不同的新制度内容，关于差旅报销的规定说明" * 10},
    )
    assert r.status_code == 200
    # 向量库里该文档仍是一份（块被替换而不是追加）
    assert len(client.vector_store._docs) == 1
    second = client.vector_store._docs[doc["id"]]["chunks"]
    assert len(second) >= 1
    # 块序号从 0 连续编号（旧的高 idx 已随 delete 清掉）
    idxs = [idx for idx, _ in second]
    assert idxs == list(range(len(second)))


def test_delete_document_removes_vectors(rag_llm):
    client, _ = rag_llm
    headers = auth_header(client, email="a@x.com")
    doc = make_doc(client, headers, content=LONG_TEXT).json()
    assert doc["id"] in client.vector_store._docs

    r = client.delete(f"/api/v1/documents/{doc['id']}", headers=headers)
    assert r.status_code == 204
    assert doc["id"] not in client.vector_store._docs  # 无孤儿向量


def test_rag_uses_low_temperature(rag_llm):
    """抗幻觉三件套之一：RAG 调用必须低温（0.1），减少自由发挥。"""
    client, llm = rag_llm
    headers = auth_header(client, email="a@x.com")
    make_doc(client, headers, content=LONG_TEXT)

    client.post(
        "/api/v1/rag/ask", headers=headers, json={"question": "年假几天？"}
    )
    assert llm.last_temperature == 0.1
