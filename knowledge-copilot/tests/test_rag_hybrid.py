"""第 7 周：混合检索（向量 + BM25 + RRF）端到端测试。

关键证明：纯向量检索对精确编号不敏感——FakeEmbeddingClient 按字符造向量，
一个只含错误码 E5023 的片段和中文问题「错误码是什么意思」字符几乎不重合，
向量路召不回；BM25 靠词面重合能命中，经 RRF 融合后答案上下文里必须有它。
"""

from tests.test_auth import auth_header

# 一段「语义相似」内容（和问题共享大量中文字符，fake 向量下距离近）
SEMANTIC_DOC = "# 常见问题\n错误码代表服务运行中出现的各类提示信息，需要按说明处理。" * 3
# 一段只有精确编号、没有语义近邻词的内容
CODE_DOC = "# 错误码表\n错误码 E5023 表示网关超时，请稍后重试。"


def test_hybrid_search_recovers_exact_code_vector_misses(rag_llm):
    client, llm = rag_llm
    headers = auth_header(client, email="a@x.com")
    client.post(
        "/api/v1/documents", headers=headers,
        json={"title": "语义文档", "content": SEMANTIC_DOC},
    )
    client.post(
        "/api/v1/documents", headers=headers,
        json={"title": "错误码表", "content": CODE_DOC},
    )

    r = client.post(
        "/api/v1/rag/ask", headers=headers,
        json={"question": "错误码 E5023 是什么意思"},
    )
    assert r.status_code == 200
    body = r.json()
    # 融合后 E5023 片段必须进了喂给 LLM 的上下文（向量单独召不回它）
    system_msg = llm.calls[-1][0]["content"]
    assert "E5023" in system_msg
    # sources 带 RRF 分与章节溯源
    srcs = body["sources"]
    code_srcs = [s for s in srcs if "E5023" in s["snippet"]]
    assert code_srcs and code_srcs[0]["rrf_score"] is not None
    assert code_srcs[0]["section"] == "错误码表"


def test_sources_are_deduplicated_to_parent_sections(rag_llm):
    """同一节的多个子块在 sources 里按父块只出现一次（上下文不重复塞）。"""
    client, _ = rag_llm
    headers = auth_header(client, email="a@x.com")
    # 单节很长，会被切成多个子块但共享同一个父块
    long_section = "# 年假制度\n" + "入职满一年有十二天带薪年假可拆分使用。" * 40
    client.post(
        "/api/v1/documents", headers=headers,
        json={"title": "手册", "content": long_section},
    )
    r = client.post(
        "/api/v1/rag/ask", headers=headers, json={"question": "年假有多少天"}
    )
    srcs = r.json()["sources"]
    parent_keys = [(s["doc_id"], s["section"]) for s in srcs]
    assert len(parent_keys) == len(set(parent_keys))


def test_zero_hits_short_circuits_without_llm(rag_llm):
    client, llm = rag_llm
    headers = auth_header(client, email="a@x.com")
    r = client.post(
        "/api/v1/rag/ask", headers=headers, json={"question": "随便问点什么"}
    )
    assert r.status_code == 200
    body = r.json()
    assert body["hit_count"] == 0
    assert body["sources"] == []
    assert body["answer"] == "根据现有资料无法回答"
    assert llm.calls == []  # 两路都空：省钱且杜绝硬编
