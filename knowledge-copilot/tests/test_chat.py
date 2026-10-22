"""第 5 周 LLM 接口测试（全部用 FakeLLMClient，不打真实网络）。"""

from tests.test_auth import auth_header

# ---- 单轮 /chat ----------------------------------------------------------


def test_chat_single_turn_returns_answer_and_usage(fake_llm):
    client, llm = fake_llm
    llm.answer = "幂等就是多次执行效果一样。"
    r = client.post(
        "/api/v1/chat",
        json={"message": "什么是幂等？"},
        headers=auth_header(client),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["answer"] == "幂等就是多次执行效果一样。"
    assert body["finish_reason"] == "stop"
    assert body["model"] == "fake-model"
    assert body["prompt_tokens"] > 0
    # 入参文本的 tiktoken 估算应被带回（建立与真实 usage 对照的直觉）
    assert body["estimated_prompt_tokens"] >= 1
    # system 提示词必须注入；模型收到 system + user 两条
    sent = llm.calls[-1]
    assert sent[0]["role"] == "system"
    assert sent[-1]["role"] == "user"


def test_chat_requires_login(fake_llm):
    client, _ = fake_llm
    r = client.post("/api/v1/chat", json={"message": "hi"})
    assert r.status_code == 401


def test_chat_empty_message_422(fake_llm):
    client, _ = fake_llm
    r = client.post(
        "/api/v1/chat", json={"message": ""}, headers=auth_header(client)
    )
    assert r.status_code == 422


def test_chat_upstream_error_mapped(fake_llm):
    # 注入的假客户端直接模拟「真实客户端翻译后」的统一错误；
    # openai 异常 → AppError 的映射在 test_llm_service 里单独验证。
    from app.core.errors import AppError

    client, llm = fake_llm
    llm.error = AppError("llm_unauthorized", "鉴权失败", 401)
    r = client.post(
        "/api/v1/chat",
        json={"message": "hi"},
        headers=auth_header(client),
    )
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "llm_unauthorized"


# ---- 多轮对话 -------------------------------------------------------------


def _new_convo(client, headers):
    return client.post(
        "/api/v1/conversations", json={"title": "记忆测试"}, headers=headers
    )


def test_create_and_list_conversations(fake_llm):
    client, _ = fake_llm
    h = auth_header(client)
    r = _new_convo(client, h)
    assert r.status_code == 201
    assert r.json()["title"] == "记忆测试"

    r2 = client.get("/api/v1/conversations", headers=h)
    assert r2.status_code == 200
    assert r2.json()["total"] == 1


def test_multi_turn_memory_uses_stored_history(fake_llm):
    client, llm = fake_llm
    h = auth_header(client)
    cid = _new_convo(client, h).json()["id"]

    # 第一轮：我叫张三
    r1 = client.post(
        f"/api/v1/conversations/{cid}/messages",
        json={"message": "我叫张三"},
        headers=h,
    )
    assert r1.status_code == 200, r1.text

    # 第二轮：我叫什么？假模型从历史里找到张三
    r2 = client.post(
        f"/api/v1/conversations/{cid}/messages",
        json={"message": "我叫什么？"},
        headers=h,
    )
    assert r2.status_code == 200, r2.text
    assert "张三" in r2.json()["assistant_message"]["content"]

    # 第二次调用时历史里应已含：user(我叫张三)/assistant/user(我叫什么)
    last_messages = llm.calls[-1]
    user_texts = [m["content"] for m in last_messages if m["role"] == "user"]
    assert any("我叫张三" in t for t in user_texts)
    # assistant 历史也被带回
    assert any(m["role"] == "assistant" for m in last_messages)

    # 两条助手回复都落库且带 token 用量（周 11 成本数据）
    listing = client.get(
        f"/api/v1/conversations/{cid}/messages", headers=h
    ).json()
    assert [m["role"] for m in listing] == [
        "user",
        "assistant",
        "user",
        "assistant",
    ]
    assert listing[1]["completion_tokens"] is not None


def test_fresh_conversation_has_no_memory(fake_llm):
    """新对话没历史，模型答不出名字（证明模型本身无状态）。"""

    client, _ = fake_llm
    h = auth_header(client)
    cid = _new_convo(client, h).json()["id"]
    r = client.post(
        f"/api/v1/conversations/{cid}/messages",
        json={"message": "我叫什么？"},
        headers=h,
    )
    assert r.status_code == 200
    assert "不知道" in r.json()["assistant_message"]["content"]


def test_other_users_conversation_returns_404(fake_llm):
    client, _ = fake_llm
    h_a = auth_header(client, email="a@x.com")
    cid = _new_convo(client, h_a).json()["id"]
    h_b = auth_header(client, email="b@x.com", name="B")
    # B 既不能读 A 的消息，也不能往 A 的对话里发
    assert (
        client.get(
            f"/api/v1/conversations/{cid}/messages", headers=h_b
        ).status_code
        == 404
    )
    r = client.post(
        f"/api/v1/conversations/{cid}/messages",
        json={"message": "偷看"},
        headers=h_b,
    )
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "conversation_not_found"


def test_messages_anonymous_401(fake_llm):
    client, _ = fake_llm
    r = client.post(
        "/api/v1/conversations/1/messages", json={"message": "x"}
    )
    assert r.status_code == 401


# ---- 流式 -----------------------------------------------------------------


def test_stream_sse_frames_and_done(fake_llm):
    import json

    client, llm = fake_llm
    llm.answer = "流式回答内容"
    with client.stream(
        "POST",
        "/api/v1/chat/stream",
        json={"message": "说点啥"},
        headers=auth_header(client),
    ) as resp:
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        text = "".join(resp.iter_text())
    # 内容被拆成多个 delta 帧（这正是打字机效果），解析所有 data 帧后拼回原文
    deltas = []
    for line in text.splitlines():
        if line.startswith("data: ") and line != "data: [DONE]":
            deltas.append(json.loads(line[len("data: ") :])["delta"])
    assert "".join(deltas) == "流式回答内容"
    assert len(deltas) >= 2
    assert text.strip().endswith("data: [DONE]")


def test_stream_error_goes_in_event_not_http_status(fake_llm):
    from app.core.errors import AppError

    client, llm = fake_llm
    llm.error = AppError("llm_rate_limited", "限流", 429)
    with client.stream(
        "POST",
        "/api/v1/chat/stream",
        json={"message": "hi"},
        headers=auth_header(client),
    ) as resp:
        # 关键：HTTP 头已经是 200，错误只能进事件流
        assert resp.status_code == 200
        text = "".join(resp.iter_text())
    assert "event: error" in text
    assert "llm_rate_limited" in text


def test_conversation_stream_persists_reply(fake_llm):
    import json

    client, llm = fake_llm
    llm.answer = "流式多轮答案"
    h = auth_header(client)
    cid = _new_convo(client, h).json()["id"]
    with client.stream(
        "POST",
        f"/api/v1/conversations/{cid}/stream",
        json={"message": "讲一句"},
        headers=h,
    ) as resp:
        assert resp.status_code == 200
        body = "".join(resp.iter_text())
    # 拼回所有 delta 帧得到完整回答
    deltas = [
        json.loads(line[6:])["delta"]
        for line in body.splitlines()
        if line.startswith("data: ") and line != "data: [DONE]"
    ]
    assert "".join(deltas) == "流式多轮答案"
    # 流结束后助手回答已用独立事务落库
    msgs = client.get(
        f"/api/v1/conversations/{cid}/messages", headers=h
    ).json()
    roles = [m["role"] for m in msgs]
    assert roles == ["user", "assistant"]
    assert msgs[-1]["content"] == "流式多轮答案"


def test_conversation_stream_unknown_conversation_404(fake_llm):
    client, _ = fake_llm
    # 头还没发时属主校验失败，应当正常返回 404，而不是开流
    r = client.post(
        "/api/v1/conversations/999/stream",
        json={"message": "hi"},
        headers=auth_header(client),
    )
    assert r.status_code == 404


# ---- 结构化输出 -----------------------------------------------------------


def test_document_tags_structured(fake_llm):
    from app.schemas import DocumentTags

    client, llm = fake_llm
    llm._structured = DocumentTags(
        summary="FastAPI 后端教程", tags=["FastAPI", "后端"], category="技术"
    )
    r = client.post(
        "/api/v1/chat/tags",
        json={"content": "本文介绍如何用 FastAPI 写后端接口"},
        headers=auth_header(client),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["category"] == "技术"
    assert len(body["tags"]) <= 5
    # 服务确实收到了用 schema 约束结构化输出的请求
    assert llm.models_for_structured[-1] is DocumentTags


def test_document_tags_login_required(fake_llm):
    client, _ = fake_llm
    r = client.post("/api/v1/chat/tags", json={"content": "x"})
    assert r.status_code == 401
