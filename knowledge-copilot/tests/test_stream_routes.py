"""第 10 周 SSE 路由集成测试：真 HTTP 流、假 LLM、临时 SQLite。

重点验证课程三条坑：
- 流式开始后的上游错误只能进 `event: error`，响应仍是 200（坑 4）；
- interrupt → resume 必须复用同一个 thread_id（坑 9）；
- 帧必须逐个以空行结束，前端按 \\n\\n 切分才不会半包（坑 2）。

用 TestClient 读完整响应体后按帧解析；真实浏览器是边收边渲染，但协议相同。
"""

from __future__ import annotations

import json

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app.api.routes.graph import get_graph_service
from app.main import app
from app.services.graph_agent import DELETE_TOOL_NAME, GraphService
from app.services.tool_client import get_tool_llm
from app.services.tool_stream import get_stream_tool_llm
from tests.fakes import (
    FakeStreamingToolLLM,
    FakeToolCallingLLM,
    tool_call,
    tool_result,
)


@pytest.fixture
def stream_client(client):
    """共享 InMemorySaver + 两个可替换假 LLM 的测试 client。"""

    saver = InMemorySaver()
    app.dependency_overrides[get_graph_service] = lambda: GraphService(saver)
    try:
        yield client
    finally:
        for dep in (get_graph_service, get_tool_llm, get_stream_tool_llm):
            app.dependency_overrides.pop(dep, None)


def _auth(client, email: str = "sse@x.com") -> dict[str, str]:
    client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "password123", "name": "sse"},
    )
    r = client.post(
        "/api/v1/auth/login", json={"email": email, "password": "password123"}
    )
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _use(fake: FakeStreamingToolLLM) -> None:
    """流式端点同时依赖两个客户端；都指向同一个脚本，避免混用不同假件。"""

    app.dependency_overrides[get_stream_tool_llm] = lambda: fake
    app.dependency_overrides[get_tool_llm] = lambda: FakeToolCallingLLM([])


def _frames(text: str) -> list[tuple[str, dict]]:
    """按 SSE 空行分帧解析；顺便断言没有半包残留。"""

    assert text.endswith("\n\n"), "最后一个事件也必须以空行结束"
    out = []
    for raw in text.strip("\n").split("\n\n"):
        lines = raw.split("\n")
        event = next(line[7:] for line in lines if line.startswith("event: "))
        data = "\n".join(line[6:] for line in lines if line.startswith("data: "))
        out.append((event, json.loads(data)))
    return out


class TestChatStream:
    def test_requires_login(self, stream_client):
        r = stream_client.post("/api/v1/graph/chat/stream", json={"message": "hi"})
        assert r.status_code == 401

    def test_validates_body_before_streaming(self, stream_client):
        headers = _auth(stream_client)
        r = stream_client.post(
            "/api/v1/graph/chat/stream", json={"message": ""}, headers=headers
        )
        # 响应头还没发出，参数错误仍走正常 422
        assert r.status_code == 422

    def test_headers_disable_proxy_buffering(self, stream_client):
        headers = _auth(stream_client)
        _use(FakeStreamingToolLLM([tool_result(content="你好")]))
        r = stream_client.post(
            "/api/v1/graph/chat/stream", json={"message": "hi"}, headers=headers
        )
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        assert r.headers["x-accel-buffering"] == "no"
        assert r.headers["cache-control"] == "no-cache"

    def test_full_event_sequence_and_typewriter_text(self, stream_client):
        headers = _auth(stream_client)
        _use(
            FakeStreamingToolLLM(
                [
                    tool_result(calls=[tool_call(id="c1")]),
                    tool_result(content="答案是 132678。"),
                ]
            )
        )
        r = stream_client.post(
            "/api/v1/graph/chat/stream", json={"message": "算 234*567"}, headers=headers
        )
        frames = _frames(r.text)
        names = [n for n, _ in frames]

        assert names[0] == "meta" and names[-1] == "done"
        assert "token" in names and "tool" in names
        # 逐字 token 拼回去就是完整答案，打字机不丢字
        text = "".join(d["delta"] for n, d in frames if n == "token")
        assert text == "答案是 132678。"
        # 工具时间线至少有一帧 running + 一帧 done
        statuses = [d["status"] for n, d in frames if n == "tool"]
        assert "running" in statuses and "done" in statuses
        done = frames[-1][1]
        assert done["finish_reason"] == "stop"
        assert done["usage"]["prompt_tokens"] == 20  # 两轮各 10，必须累加

    def test_meta_thread_id_is_user_scoped(self, stream_client):
        headers = _auth(stream_client)
        _use(FakeStreamingToolLLM([tool_result(content="ok")]))
        frames = _frames(
            stream_client.post(
                "/api/v1/graph/chat/stream", json={"message": "hi"}, headers=headers
            ).text
        )
        thread_id = frames[0][1]["thread_id"]
        assert thread_id.startswith("u1:")
        assert frames[0][1]["model"]

    def test_sources_event_with_prefetch(self, stream_client):
        headers = _auth(stream_client)
        _use(FakeStreamingToolLLM([tool_result(content="ok")]))
        # prefetch=True 但没注入 retriever → W9 图短路，仍应正常结束（不报错）
        frames = _frames(
            stream_client.post(
                "/api/v1/graph/chat/stream",
                json={"message": "hi", "prefetch": True},
                headers=headers,
            ).text
        )
        assert frames[-1][0] == "done"


class TestStreamErrors:
    def test_upstream_error_goes_into_event_stream_not_500(self, stream_client):
        """流已开始后模型抛异常：HTTP 仍是 200，错误进 event: error。"""

        headers = _auth(stream_client)
        _use(
            FakeStreamingToolLLM(
                [tool_result(content="开头")], raise_at=RuntimeError("上游超时")
            )
        )
        r = stream_client.post(
            "/api/v1/graph/chat/stream", json={"message": "hi"}, headers=headers
        )
        assert r.status_code == 200, "状态码已经发出，不能变成 500"
        frames = _frames(r.text)
        names = [n for n, _ in frames]
        assert "error" in names
        # agent 节点把异常写进 state.error，图继续走 END 而不是抛 500；
        # done 的 finish_reason 必须是 error，前端才能标错误态并给「重试」按钮。
        assert frames[-1][0] == "done"
        assert frames[-1][1]["finish_reason"] == "error"


class TestInterruptResumeStream:
    def test_interrupt_then_resume_same_thread(self, stream_client):
        """确认卡片必须复用首轮 meta.thread_id，且 resume 在同一协议下继续吐帧。"""

        import json as _json

        headers = _auth(stream_client)
        args = _json.dumps({"doc_id": 7, "reason": "清理"})
        fake = FakeStreamingToolLLM(
            [
                tool_result(
                    calls=[tool_call(id="d1", name=DELETE_TOOL_NAME, arguments=args)]
                ),
                tool_result(content="已取消删除。"),
            ]
        )
        _use(fake)
        first = _frames(
            stream_client.post(
                "/api/v1/graph/chat/stream", json={"message": "删掉文档 7"}, headers=headers
            ).text
        )
        thread_id = first[0][1]["thread_id"]
        interrupts = [d for n, d in first if n == "interrupt"]
        assert len(interrupts) == 1
        assert interrupts[0]["type"] == "confirm"
        assert interrupts[0]["thread_id"] == thread_id
        assert first[-1][1]["finish_reason"] == "interrupted"

        second = _frames(
            stream_client.post(
                "/api/v1/graph/resume/stream",
                json={"thread_id": thread_id, "decision": "denied"},
                headers=headers,
            ).text
        )
        assert second[0][0] == "meta"
        assert second[0][1]["thread_id"] == thread_id
        assert second[0][1]["resumed"] is True
        assert second[-1][0] == "done"
        # 真实 LLM 冒烟发现：confirm 节点不经过 agent 的流式回调，若不主动广播，
        # resume 后前端新气泡永远空白，审批结论只藏在工具时间线里。
        resumed_text = "".join(d["delta"] for n, d in second if n == "token")
        assert "已取消删除。" in resumed_text

    def test_resume_without_pending_interrupt_is_400(self, stream_client):
        headers = _auth(stream_client)
        _use(FakeStreamingToolLLM([]))
        r = stream_client.post(
            "/api/v1/graph/resume/stream",
            json={"thread_id": "u1:nope", "decision": "approved"},
            headers=headers,
        )
        # 检查发生在响应头之前，仍可用正常 HTTP 错误
        assert r.status_code == 400
        assert r.json()["error"]["code"] == "no_pending_interrupt"

    def test_other_user_cannot_resume_thread(self, stream_client):
        """thread 带 u{id}: 前缀：换用户后同一 id 落到不同命名空间。"""

        import json as _json

        h1 = _auth(stream_client, "sse-a@x.com")
        args = _json.dumps({"doc_id": 7})
        fake = FakeStreamingToolLLM(
            [tool_result(calls=[tool_call(id="d1", name=DELETE_TOOL_NAME, arguments=args)])]
        )
        _use(fake)
        first = _frames(
            stream_client.post(
                "/api/v1/graph/chat/stream", json={"message": "删 7"}, headers=h1
            ).text
        )
        thread_id = first[0][1]["thread_id"]
        h2 = _auth(stream_client, "sse-b@x.com")
        r = stream_client.post(
            "/api/v1/graph/resume/stream",
            json={"thread_id": thread_id, "decision": "approved"},
            headers=h2,
        )
        # 用户 B 的 key 是 u2:u1:xxx，找不到 B 名下的待确认点
        assert r.status_code == 400
