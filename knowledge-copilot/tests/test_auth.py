"""认证流程测试：注册、登录、JWT 保护、密码哈希。"""


def register(client, email="a@x.com", password="pw123456", name="A"):
    return client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "name": name},
    )


def auth_header(client, email="a@x.com", password="pw123456", name="A"):
    """注册并登录，返回带 Bearer token 的请求头（测试套路）。"""
    register(client, email=email, password=password, name=name)
    r = client.post(
        "/api/v1/auth/login", json={"email": email, "password": password}
    )
    assert r.status_code == 200, r.text
    token = r.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_register_success(client):
    r = register(client)
    assert r.status_code == 201
    body = r.json()
    assert body["email"] == "a@x.com"
    assert body["role"] == "user"
    # 出参绝不能带密码哈希
    assert "hashed_password" not in body


def test_register_duplicate_email_conflict(client):
    assert register(client).status_code == 201
    # 大小写归一化后也算同一邮箱
    r = register(client, email="A@x.com")
    # 409 Conflict：资源（邮箱）已存在，防止注册出两个大小写不同的重复账号
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "email_registered"


def test_register_weak_password_rejected(client):
    r = register(client, password="short")  # < 8 位
    # 422：入参不满足 schema 约束（密码长度），在校验层就被挡，弱密码进不了库
    assert r.status_code == 422


def test_login_wrong_password_unified_401(client):
    register(client)
    r = client.post(
        "/api/v1/auth/login", json={"email": "a@x.com", "password": "wrongpass"}
    )
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "invalid_credentials"


def test_login_unknown_email_same_401(client):
    # 邮箱不存在与密码错误返回完全相同的错误，防枚举
    r = client.post(
        "/api/v1/auth/login", json={"email": "nobody@x.com", "password": "pw123456"}
    )
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "invalid_credentials"


def test_protected_route_requires_token(client):
    assert client.get("/api/v1/documents").status_code == 401


def test_me_returns_current_user(client):
    headers = auth_header(client)
    r = client.get("/api/v1/auth/me", headers=headers)
    assert r.status_code == 200
    assert r.json()["email"] == "a@x.com"


def test_garbage_token_rejected(client):
    r = client.get(
        "/api/v1/auth/me", headers={"Authorization": "Bearer not.a.jwt"}
    )
    assert r.status_code == 401
