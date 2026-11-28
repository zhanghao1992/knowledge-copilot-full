"""W10 后半轮：修 W5 遗留的两笔债。

1. 流式失败 / 断连时，开流前 INSERT 的 user 消息不该永远挂着（没有配对回答）；
2. `include_usage` 换来的收尾 usage chunk 要真正落到 messages 表，而不是继续
   写 tiktoken 估算值（估算不是计费依据）。

只测 /conversations/{id}/stream 这条多轮落库链路：单轮 /chat/stream 不落库。
"""

from app.services.llm import estimate_tokens
from tests.test_auth import auth_header


def _new_convo(client, headers):
    return client.post(
        "/api/v1/conversations", headers=headers, json={"title": "流式会话"}
    ).json()["id"]


def _messages(client, headers, cid):
    return client.get(f"/api/v1/conversations/{cid}/messages", headers=headers).json()


def test_stream_failure_discards_dangling_user_message(fake_llm):
    """模型流报错 → event: error，库里不能留下一条孤零零的 user 消息。"""

    from app.core.errors import AppError

    client, llm = fake_llm
    llm.error = AppError("llm_rate_limited", "限流", 429)
    h = auth_header(client)
    cid = _new_convo(client, h)

    with client.stream(
        "POST",
        f"/api/v1/conversations/{cid}/stream",
        json={"message": "讲一句"},
        headers=h,
    ) as resp:
        assert resp.status_code == 200  # 头已发出，错误只能进事件流
        body = "".join(resp.iter_text())
    assert "event: error" in body
    assert "llm_rate_limited" in body
    assert _messages(client, h, cid) == []


def test_stream_persists_real_usage_from_include_usage(fake_llm):
    """有真实 usage 时优先写真实值，不再用估算覆盖。"""

    client, llm = fake_llm
    llm.answer = "流式多轮答案"
    llm.stream_usage = {"prompt_tokens": 123, "completion_tokens": 7}
    h = auth_header(client)
    cid = _new_convo(client, h)

    with client.stream(
        "POST",
        f"/api/v1/conversations/{cid}/stream",
        json={"message": "讲一句"},
        headers=h,
    ) as resp:
        assert resp.status_code == 200
        "".join(resp.iter_text())

    msgs = _messages(client, h, cid)
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[-1]["prompt_tokens"] == 123
    assert msgs[-1]["completion_tokens"] == 7


def test_stream_without_usage_falls_back_to_estimate(fake_llm, monkeypatch):
    """上游不给 usage chunk（老端点/假客户端）时仍退回本地估算，不能写 0。"""

    client, llm = fake_llm

    async def no_usage_stream(messages, *, temperature=0.3, max_tokens=None, usage_sink=None):
        yield "回答内容"

    monkeypatch.setattr(llm, "stream_chat", no_usage_stream)
    h = auth_header(client)
    cid = _new_convo(client, h)

    with client.stream(
        "POST",
        f"/api/v1/conversations/{cid}/stream",
        json={"message": "讲一句"},
        headers=h,
    ) as resp:
        assert resp.status_code == 200
        "".join(resp.iter_text())

    msgs = _messages(client, h, cid)
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[-1]["prompt_tokens"] > 0
    assert msgs[-1]["completion_tokens"] == estimate_tokens("回答内容")


def test_stream_cancelled_discards_dangling_turn(fake_llm, monkeypatch):
    """用户点「停止」等价于生成器被取消：CancelledError 不属 Exception，
    只有 finally 能兜住，清理后库里不能留下半截对话。

    TestClient 的 iter_text 会把假模型的流一次性读完，模拟不出真实断连，
    所以直接让假生成器抛 CancelledError 来触发同一条代码路径。
    """

    import asyncio

    client, llm = fake_llm

    async def cancelled_stream(
        messages, *, temperature=0.3, max_tokens=None, usage_sink=None
    ):
        yield "前半段"
        raise asyncio.CancelledError()

    monkeypatch.setattr(llm, "stream_chat", cancelled_stream)
    h = auth_header(client)
    cid = _new_convo(client, h)

    try:
        with client.stream(
            "POST",
            f"/api/v1/conversations/{cid}/stream",
            json={"message": "讲一句"},
            headers=h,
        ) as resp:
            assert resp.status_code == 200
            "".join(resp.iter_text())
    except BaseException:  # noqa: BLE001 取消会穿出 SSE 生成器，测试只关心副作用
        pass

    assert _messages(client, h, cid) == []
