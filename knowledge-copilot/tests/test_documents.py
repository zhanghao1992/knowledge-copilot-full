"""documents 资源测试：登录保护、属主隔离（IDOR）、分页、CRUD。"""

from tests.test_auth import auth_header, register


def make_doc(client, headers, title="t", content="c"):
    return client.post(
        "/api/v1/documents",
        headers=headers,
        json={"title": title, "content": content},
    )


def test_create_document_owner_taken_from_token(client):
    headers = auth_header(client, email="a@x.com")
    # 请求体里伪造 owner_id=别人，必须被忽略
    r = client.post(
        "/api/v1/documents",
        headers=headers,
        json={"title": "我的文档", "content": "正文", "owner_id": 999},
    )
    assert r.status_code == 201
    body = r.json()
    assert body["owner_id"] == 1  # 属于当前登录用户，而不是 999


def test_list_only_my_documents_with_pagination(client):
    a = auth_header(client, email="a@x.com")
    b = auth_header(client, email="b@x.com")
    for i in range(3):
        assert make_doc(client, a, title=f"a-{i}").status_code == 201
    assert make_doc(client, b, title="b-0").status_code == 201

    r = client.get("/api/v1/documents", headers=a)
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 3
    assert len(body["items"]) == 3
    assert all(d["owner_id"] == 1 for d in body["items"])

    # B 只看到自己的 1 篇
    rb = client.get("/api/v1/documents", headers=b)
    assert rb.json()["total"] == 1

    # 分页
    rp = client.get("/api/v1/documents?skip=0&limit=2", headers=a)
    assert rp.json()["total"] == 3 and len(rp.json()["items"]) == 2


def test_get_other_users_document_returns_404(client):
    """IDOR 攻击实验：A 拿 B 的文档 id，必须 404（不是 403）。"""
    a = auth_header(client, email="a@x.com")
    b = auth_header(client, email="b@x.com")
    b_doc = make_doc(client, b, title="B 的私密文档").json()

    r = client.get(f"/api/v1/documents/{b_doc['id']}", headers=a)
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "document_not_found"


def test_patch_and_delete_other_users_document_denied(client):
    a = auth_header(client, email="a@x.com")
    b = auth_header(client, email="b@x.com")
    b_doc = make_doc(client, b).json()

    assert (
        client.patch(
            f"/api/v1/documents/{b_doc['id']}",
            headers=a,
            json={"title": "被我改了"},
        ).status_code
        == 404
    )
    assert client.delete(f"/api/v1/documents/{b_doc['id']}", headers=a).status_code == 404
    # B 的文档还在
    assert client.get(f"/api/v1/documents/{b_doc['id']}", headers=b).status_code == 200


def test_owner_full_crud_lifecycle(client):
    headers = auth_header(client)
    doc_id = make_doc(client, headers, title="原标题", content="原正文").json()["id"]

    # 局部更新
    r = client.patch(f"/api/v1/documents/{doc_id}", headers=headers, json={"title": "新标题"})
    assert r.status_code == 200 and r.json()["title"] == "新标题"
    assert r.json()["content"] == "原正文"  # 没传的字段不变

    # 删除
    assert client.delete(f"/api/v1/documents/{doc_id}", headers=headers).status_code == 204
    assert client.get(f"/api/v1/documents/{doc_id}", headers=headers).status_code == 404


def test_anonymous_cannot_create(client):
    # 先注册一个用户存在，但不带 token 仍不能建文档
    register(client)
    assert make_doc(client, {}).status_code in (401, 403)
