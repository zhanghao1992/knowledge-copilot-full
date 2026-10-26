"""RBAC 测试：/admin/users 仅 admin 可访问，并验证聚合的文档数。"""

import asyncio

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.test_auth import auth_header


def promote_to_admin(db_path: str, email: str) -> None:
    """测试专用：绕过 API 直接把某用户提升为 admin（模拟后台/种子数据）。"""

    async def _run() -> None:
        engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
        try:
            async with engine.begin() as conn:
                await conn.execute(
                    text("UPDATE users SET role='admin' WHERE email=:e"),
                    {"e": email},
                )
        finally:
            await engine.dispose()

    asyncio.run(_run())


def test_normal_user_forbidden(client):
    headers = auth_header(client, email="u@x.com")
    r = client.get("/api/v1/admin/users", headers=headers)
    # 已登录但权限不足 → 403（系统知道你是谁，只是不让进）
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "forbidden"


def test_anonymous_forbidden(client):
    # 没带 token、身份未知 → 401（先去登录）；401/403 混用会让前端鉴权分支写错
    assert client.get("/api/v1/admin/users").status_code == 401


def test_admin_sees_users_with_document_counts(client):
    # 普通用户 a 有 2 篇，admin 用户 0 篇
    a = auth_header(client, email="a@x.com")
    client.post("/api/v1/documents", headers=a, json={"title": "d1"})
    client.post("/api/v1/documents", headers=a, json={"title": "d2"})

    admin = auth_header(client, email="boss@x.com")
    promote_to_admin(client.db_path, "boss@x.com")

    r = client.get("/api/v1/admin/users", headers=admin)
    assert r.status_code == 200, r.text
    rows = {u["email"]: u for u in r.json()}
    assert rows["a@x.com"]["document_count"] == 2
    assert rows["boss@x.com"]["document_count"] == 0
    assert rows["boss@x.com"]["role"] == "admin"
