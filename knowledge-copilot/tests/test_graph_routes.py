"""第 9 周图路由集成测试：鉴权、thread 归属隔离、interrupt → resume 的 HTTP 时序。

用 conftest 的 client（临时 SQLite）再把图依赖换成「用例内共享的 InMemorySaver」：
saver 不能在每次请求里 new，否则 resume 找不到断点；也不能用 lifespan 的真实 sqlite
文件，避免测试之间串状态、污染 .checkpoints/。
"""

from __future__ import annotations

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app import crud
from app.api.routes.graph import get_graph_service
from app.main import app
from app.services.graph_agent import DELETE_TOOL_NAME, GraphService
from app.services.tool_client import get_tool_llm
from tests.fakes import FakeToolCallingLLM, tool_call, tool_result


@pytest.fixture
def graph_client(client):
    """共享 InMemorySaver 的测试 client（cleanup 由依赖顺序保证）。"""

    saver = InMemorySaver()
    app.dependency_overrides[get_graph_service] = lambda: GraphService(saver)
    try:
        yield client, saver
    finally:
        app.dependency_overrides.pop(get_graph_service, None)


def _auth(client, email: str = "graph@x.com") -> dict[str, str]:
    client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "password123", "name": "graph"},
    )
    r = client.post(
        "/api/v1/auth/login", json={"email": email, "password": "password123"}
    )
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _use(llm: FakeToolCallingLLM) -> None:
    app.dependency_overrides[get_tool_llm] = lambda: llm


def _delete_request(**extra) -> FakeToolCallingLLM:
    import json

    args = json.dumps({"doc_id": 7, "reason": "清理", **extra})
    return FakeToolCallingLLM(
        [tool_result(calls=[tool_call(id="d1", name=DELETE_TOOL_NAME, arguments=args)])]
    )


def test_graph_chat_requires_login(graph_client):
    """图能读私有文档、能触发删除，匿名一律 401。"""

    client, _ = graph_client
    r = client.post("/api/v1/graph/chat", json={"message": "hi"})
    assert r.status_code == 401


def test_graph_chat_returns_done_with_steps_and_thread_key(graph_client):
    """一次完整 ReAct：答案 + 节点时间线 + 带用户前缀的 checkpoint key。"""

    client, _ = graph_client
    _use(
        FakeToolCallingLLM(
            [
                tool_result(calls=[tool_call(id="c1")]),
                tool_result(content="答案是 132678。"),
            ]
        )
    )
    r = client.post(
        "/api/v1/graph/chat", json={"message": "234*567"}, headers=_auth(client)
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "done" and body["answer"] == "答案是 132678。"
    assert body["thread_id"].startswith("u") and ":" in body["thread_id"]
    assert [s["node"] for s in body["steps"]] == ["retrieve", "agent", "tools", "agent"]
    assert body["error"] is None and body["interrupt"] is None


def test_same_thread_id_is_isolated_between_users(graph_client):
    """课程坑 4：两个用户都传 thread_id=shared，也落在不同命名空间。"""

    client, _ = graph_client
    headers_a = _auth(client, "ga@x.com")
    headers_b = _auth(client, "gb@x.com")
    _use(FakeToolCallingLLM([tool_result(content="A 的回答"), tool_result(content="B 的回答")]))
    ra = client.post(
        "/api/v1/graph/chat",
        json={"message": "A 的问题", "thread_id": "shared"},
        headers=headers_a,
    )
    rb = client.post(
        "/api/v1/graph/chat",
        json={"message": "B 的问题", "thread_id": "shared"},
        headers=headers_b,
    )
    assert ra.status_code == rb.status_code == 200
    tid_a, tid_b = ra.json()["thread_id"], rb.json()["thread_id"]
    assert tid_a != tid_b

    # B 拿 A 的完整 key 去读快照：前缀不一致 → 落到 B 自己的命名空间，读到空状态
    peek = client.get(f"/api/v1/graph/state/{tid_a}", headers=headers_b)
    assert peek.status_code == 200
    assert peek.json()["messages"] == 0 and peek.json()["next"] == []


def test_interrupt_then_denied_resume_via_http(graph_client):
    """chat → state → resume 全链路；chat 返回的完整 key 原样回传必须能定位断点。"""

    client, _ = graph_client
    _use(_delete_request())
    headers = _auth(client)
    r = client.post(
        "/api/v1/graph/chat", json={"message": "删掉文档 7"}, headers=headers
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "interrupted"
    assert body["interrupt"]["type"] == "confirm"
    assert body["interrupt"]["action"]["doc_id"] == 7
    tid = body["thread_id"]

    snap = client.get(f"/api/v1/graph/state/{tid}", headers=headers)
    assert snap.status_code == 200, snap.text
    assert "confirm" in snap.json()["next"]

    r2 = client.post(
        "/api/v1/graph/resume",
        json={"thread_id": tid, "decision": "denied"},
        headers=headers,
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["status"] == "done"
    assert "已取消删除" in r2.json()["answer"]

    # 已完成的 thread 不能再 resume，避免误触发一轮新执行
    r3 = client.post(
        "/api/v1/graph/resume",
        json={"thread_id": tid, "decision": "approved"},
        headers=headers,
    )
    assert r3.status_code == 400
    assert r3.json()["error"]["code"] == "no_pending_interrupt"


def test_resume_approved_deletes_only_with_server_identity(graph_client, monkeypatch):
    """批准后才执行删除；模型参数塞 user_id / role 也改不了属主。"""

    client, _ = graph_client
    deleted: list[tuple[int, int]] = []

    async def fake_delete(_db, doc_id: int, owner_id: int) -> bool:
        deleted.append((doc_id, owner_id))
        return True

    monkeypatch.setattr(crud.document, "delete_for_user", fake_delete)
    _use(_delete_request(user_id=999, role="admin"))
    headers = _auth(client)
    r = client.post(
        "/api/v1/graph/chat", json={"message": "删掉文档 7"}, headers=headers
    )
    tid = r.json()["thread_id"]
    r2 = client.post(
        "/api/v1/graph/resume",
        json={"thread_id": tid, "decision": "approved"},
        headers=headers,
    )
    assert r2.status_code == 200, r2.text
    assert "文档已删除" in r2.json()["answer"]
    assert len(deleted) == 1 and deleted[0][0] == 7 and deleted[0][1] != 999


def test_resume_without_pending_interrupt_returns_400(graph_client):
    """不存在的 thread 直接 400，而不是悄悄跑一次新图。"""

    client, _ = graph_client
    r = client.post(
        "/api/v1/graph/resume",
        json={"thread_id": "nope", "decision": "approved"},
        headers=_auth(client),
    )
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "no_pending_interrupt"


def test_resume_rejects_unknown_decision(graph_client):
    """decision 是 Literal 白名单，拼错进不了图（422）。"""

    client, _ = graph_client
    r = client.post(
        "/api/v1/graph/resume",
        json={"thread_id": "x", "decision": "maybe"},
        headers=_auth(client),
    )
    assert r.status_code == 422
