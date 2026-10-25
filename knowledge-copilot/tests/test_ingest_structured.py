"""第 7 周：ingest 接结构化切块 + 向量库/BM25 双写测试。

通过 HTTP 走完整链路：上传 Markdown 文档 → structure_text 父子切块 →
子块文本+溯源元数据同时写进向量库与 BM25 索引，父块只进 BM25 语料；
删除文档两边都清。
"""

from tests.test_auth import auth_header

MD = """# 员工手册

这是开头的一段说明文字。

## 错误码表

错误码 E5023 表示网关超时，请稍后重试。
错误码 E4044 表示资源不存在。

## 年假制度

入职满一年每年享有十二天带薪年假，可拆分使用。
"""


def _make_md(client, headers, *, title="手册", content=MD):
    return client.post(
        "/api/v1/documents",
        headers=headers,
        json={"title": title, "content": content},
    )


def test_ingest_writes_structured_metadata_to_vector_store(client):
    headers = auth_header(client, email="a@x.com")
    r = _make_md(client, headers)
    assert r.status_code == 201
    doc_id = r.json()["id"]

    chunks = client.vector_store._docs[doc_id]["chunks"]
    # 至少切出两个章节的块
    assert len(chunks) >= 2
    sections = {extra.get("section") for _, _, _, extra in chunks}
    assert "错误码表" in sections
    # 溯源元数据：标题链 + 字符位置
    for _, _, _, extra in chunks:
        assert extra.get("section_path")
        assert "char_start" in extra


def test_ingest_writes_bm25_index_with_parent_text(client):
    headers = auth_header(client, email="a@x.com")
    doc_id = _make_md(client, headers).json()["id"]

    # 关键词一路：精确错误码必须命中（向量对编号不敏感，这正是混合检索的意义）
    hits = client.keyword_index.search(query="E5023", owner_id=1, top_k=3)
    assert hits
    assert hits[0].doc_id == doc_id
    # 父块（整节原文）可查表，且比子块完整
    parent = client.keyword_index.get_parent_text(doc_id, hits[0].chunk_idx)
    assert parent is not None
    assert "错误码表" in parent
    assert "E4044" in parent  # 同一节的内容都在父块里


def test_bm25_index_respects_owner_isolation(client):
    auth_header(client, email="a@x.com")  # 建 A 账号但不建文档
    b = auth_header(client, email="b@x.com")
    _make_md(client, b, title="B 的手册")
    assert client.keyword_index.search(query="E5023", owner_id=1, top_k=3) == []


def test_reindex_replaces_chunks_in_both_stores(client):
    headers = auth_header(client, email="a@x.com")
    doc_id = _make_md(client, headers).json()["id"]

    r = client.patch(
        f"/api/v1/documents/{doc_id}",
        headers=headers,
        json={"content": "# 全新章节\n这是重写后的内容，完全不同。"},
    )
    assert r.status_code == 200
    # 旧关键词在 BM25 索引里已随幂等重灌消失
    assert client.keyword_index.search(query="E5023", owner_id=1, top_k=3) == []
    hits = client.keyword_index.search(query="全新", owner_id=1, top_k=3)
    assert hits and hits[0].doc_id == doc_id


def test_delete_clears_both_stores(client):
    headers = auth_header(client, email="a@x.com")
    doc_id = _make_md(client, headers).json()["id"]
    assert client.keyword_index.search(query="E5023", owner_id=1, top_k=1)

    r = client.delete(f"/api/v1/documents/{doc_id}", headers=headers)
    assert r.status_code == 204
    assert doc_id not in client.vector_store._docs
    assert client.keyword_index.search(query="E5023", owner_id=1, top_k=1) == []
    assert client.keyword_index.get_parent_text(doc_id, 0) is None
