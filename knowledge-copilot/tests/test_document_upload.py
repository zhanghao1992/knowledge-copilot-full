"""第 10 周后半轮：文件上传 → 202 → BackgroundTasks → 状态轮询。

重点验证三件事：
1. 响应在索引完成**之前**就回来（body 里是 processing），索引结果由 /status 轮询拿到；
2. 后台任务用独立短事务写库，能跨「请求级 session 已关闭」这道边界；
3. 解析/embedding 失败不会变成 500 或悬挂的 processing，而是落成 failed + 可重试。

TestClient 会在返回响应前把 BackgroundTasks 跑完（响应体在任务之前就已序列化），
所以断言「202 的 body 是 processing / 随后的 GET 是终态」正好覆盖这个时序。
"""

import io

from tests.test_auth import auth_header


def _upload(client, headers, name, payload, *, title=None, content_type="application/octet-stream"):
    """multipart 上传的薄封装：files 给文件，data 给可选的 title 表单字段。"""

    data = {"title": title} if title is not None else {}
    return client.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={"file": (name, payload, content_type)},
        data=data,
    )


def _status(client, headers, doc_id):
    return client.get(f"/api/v1/documents/{doc_id}/status", headers=headers)


def test_upload_returns_202_before_index_and_ready_on_poll(client):
    headers = auth_header(client, email="a@x.com")
    r = _upload(
        client,
        headers,
        "notes.md",
        "# 章节一\n\n向量检索的正文内容。\n\n## 章节二\n\n更多细节。".encode(),
        title="我的笔记",
    )
    assert r.status_code == 202
    body = r.json()
    # 关键：此刻只落了占位行，状态绝不是 ready
    assert body["status"] == "processing"
    assert body["index_progress"] == 0
    assert body["poll_url"] == f"/api/v1/documents/{body['id']}/status"

    s = _status(client, headers, body["id"])
    assert s.status_code == 200
    state = s.json()
    assert state["status"] == "ready"
    assert state["terminal"] is True
    assert state["poll_after_ms"] == 0
    assert state["index_progress"] == 100
    assert state["chunk_count"] >= 1
    assert state["source_filename"] == "notes.md"
    assert state["index_error"] is None

    detail = client.get(f"/api/v1/documents/{body['id']}", headers=headers).json()
    assert detail["title"] == "我的笔记"
    assert "章节一" in detail["content"]
    assert detail["status"] == "ready"
    assert detail["chunk_count"] >= 1


def test_upload_docx_is_parsed_by_doc_loader(client):
    """用真的 .docx 字节走一遍解析器分发，确认不是只有 .md 能传。"""

    import docx

    document = docx.Document()
    document.add_paragraph("正文段落", style="Heading 1")
    document.add_paragraph("普通段落内容")
    buffer = io.BytesIO()
    document.save(buffer)

    headers = auth_header(client, email="a@x.com")
    r = _upload(client, headers, "report.docx", buffer.getvalue())
    assert r.status_code == 202
    state = _status(client, headers, r.json()["id"]).json()
    assert state["status"] == "ready"
    detail = client.get(f"/api/v1/documents/{r.json()['id']}", headers=headers).json()
    assert "# 正文段落" in detail["content"]
    assert "普通段落内容" in detail["content"]


def test_unsupported_format_rejected_before_any_row_is_created(client):
    headers = auth_header(client, email="a@x.com")
    r = _upload(client, headers, "virus.exe", b"MZ\x00\x00")
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "unsupported_file_format"
    # 前置校验在落库之前，不能给非法文件留一行脏数据
    assert client.get("/api/v1/documents", headers=headers).json()["total"] == 0


def test_oversized_upload_returns_413(client, monkeypatch):
    """把上限临时调小，避免真的构造 10 MB 请求体。"""

    from app.api.routes import documents as routes_module

    monkeypatch.setattr(routes_module, "MAX_UPLOAD_BYTES", 16)
    headers = auth_header(client, email="a@x.com")
    r = _upload(client, headers, "big.md", b"x" * 64)
    assert r.status_code == 413
    assert r.json()["error"]["code"] == "file_too_large"


def test_corrupt_pdf_becomes_failed_with_reason(client):
    """扩展名合法但解析失败：后台任务必须把状态落到 failed，而不是抛 500。"""

    headers = auth_header(client, email="a@x.com")
    r = _upload(client, headers, "broken.pdf", b"this is not a pdf")
    assert r.status_code == 202
    state = _status(client, headers, r.json()["id"]).json()
    assert state["status"] == "failed"
    assert state["terminal"] is True
    assert state["index_progress"] < 100
    assert "解析失败" in (state["index_error"] or "")


def test_status_endpoint_is_owner_isolated(client):
    a = auth_header(client, email="a@x.com")
    b = auth_header(client, email="b@x.com")
    doc_id = _upload(client, a, "a.md", "A 的私有文档".encode()).json()["id"]
    r = _status(client, b, doc_id)
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "document_not_found"
    assert _status(client, a, doc_id).status_code == 200


def test_reindex_recovers_from_embedding_failure(client, monkeypatch):
    """embedding 挂掉 → failed；恢复后点「重新索引」→ ready。"""

    from app.services import ingest_service

    class BoomEmbedder:
        async def aembed_texts(self, texts):
            raise RuntimeError("embedding service down")

    headers = auth_header(client, email="a@x.com")
    created = client.post(
        "/api/v1/documents",
        headers=headers,
        json={"title": "t", "content": "一段需要重建索引的正文"},
    ).json()
    doc_id = created["id"]

    monkeypatch.setattr(
        ingest_service, "get_embedding_client", lambda: BoomEmbedder()
    )
    r = client.post(f"/api/v1/documents/{doc_id}/reindex", headers=headers)
    assert r.status_code == 202
    failed = _status(client, headers, doc_id).json()
    assert failed["status"] == "failed"
    assert "embedding service down" in (failed["index_error"] or "")

    monkeypatch.undo()
    again = client.post(f"/api/v1/documents/{doc_id}/reindex", headers=headers)
    assert again.status_code == 202
    recovered = _status(client, headers, doc_id).json()
    assert recovered["status"] == "ready"
    assert recovered["index_progress"] == 100
    assert recovered["index_error"] is None


def test_reindex_rejects_empty_content(client):
    headers = auth_header(client, email="a@x.com")
    doc_id = client.post(
        "/api/v1/documents", headers=headers, json={"title": "empty", "content": ""}
    ).json()["id"]
    r = client.post(f"/api/v1/documents/{doc_id}/reindex", headers=headers)
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "document_empty"
