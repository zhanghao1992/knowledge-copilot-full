"""第 12 周：Langfuse 云后端的离线测试（假 client，零网络、零密钥、零费用）。

真实 SDK 的端到端上报由 scripts/week12_langfuse_smoke.py --local 覆盖；
这里断言的是「W11 Span → Langfuse observation」的翻译逻辑：
trace 归一化、父子链接、类型映射、usage / version / level、脱敏边界与容错。
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.observability import (
    LangfuseTracer,
    configure_tracer,
    langfuse_trace_id,
    reset_trace_context,
    reset_tracer,
    set_trace_context,
    shutdown_tracer,
    span,
)


class FakeObservation:
    """只实现 SDK observation 用到的 id / update / end。"""

    def __init__(self, oid: str, *, raise_on_update: bool = False) -> None:
        self.id = oid
        self.updates: list[dict[str, Any]] = []
        self.ended = False
        self.raise_on_update = raise_on_update

    def update(self, **kwargs: Any) -> FakeObservation:
        if self.raise_on_update:
            raise RuntimeError("SDK update failed")
        self.updates.append(kwargs)
        return self

    def end(self, end_time: int | None = None) -> FakeObservation:
        self.ended = True
        return self


class FakeLangfuseClient:
    """记录所有 SDK 调用，便于断言「上报了什么、没上报什么」。"""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.observations: list[FakeObservation] = []
        self.flush_count = 0
        self.shutdown_count = 0
        self.fail_start = False
        self.fail_update = False

    def start_observation(self, **kwargs: Any) -> FakeObservation:
        if self.fail_start:
            raise RuntimeError("SDK unavailable")
        self.calls.append(kwargs)
        obs = FakeObservation(
            f"{len(self.observations) + 1:016x}",
            raise_on_update=self.fail_update,
        )
        self.observations.append(obs)
        return obs

    def flush(self) -> None:
        self.flush_count += 1

    def shutdown(self) -> None:
        self.shutdown_count += 1


@pytest.fixture
def fake() -> FakeLangfuseClient:
    return FakeLangfuseClient()


@pytest.fixture(autouse=True)
def _isolate_tracer():
    reset_tracer()
    yield
    reset_tracer()


@pytest.fixture
def tracer(fake: FakeLangfuseClient) -> LangfuseTracer:
    backend = configure_tracer("langfuse", client=fake)
    assert isinstance(backend, LangfuseTracer)
    return backend


def _with_context(request_id: str = "req-1"):
    """返回 (token)；用例在 finally 里 reset_trace_context(token)。"""
    return set_trace_context(request_id=request_id, user_id=7, feature="rag")


def test_trace_id_is_deterministic_w3c_hex() -> None:
    first = langfuse_trace_id("报障-req-中文-1")
    assert first == langfuse_trace_id("报障-req-中文-1")
    assert len(first) == 32
    assert all(c in "0123456789abcdef" for c in first)
    valid = "a" * 32
    assert langfuse_trace_id(valid) == valid  # 已是 W3C id 时原样透传


def test_configure_uses_injected_client(fake, tracer) -> None:
    assert isinstance(tracer, LangfuseTracer)
    assert fake.calls == []  # 只是装配，不触发任何上报


def test_span_tree_links_parent_by_sdk_observation_id(fake, tracer) -> None:
    token = _with_context("req-tree")
    try:
        with span("http.request", method="GET", path="/api/v1/health"):
            with span("llm.chat", model="fake-model"):
                pass
    finally:
        reset_trace_context(token)

    assert [c["name"] for c in fake.calls] == ["http.request", "llm.chat"]
    root_call, child_call = fake.calls
    root_id = fake.observations[0].id
    assert root_call["trace_context"] == {
        "trace_id": langfuse_trace_id("req-tree")
    }
    assert child_call["trace_context"] == {
        "trace_id": langfuse_trace_id("req-tree"),
        "parent_span_id": root_id,  # 必须是 SDK 的 observation id
    }
    assert all(obs.ended for obs in fake.observations)


def test_observation_types_and_model(fake, tracer) -> None:
    token = _with_context()
    try:
        with span("rag.hybrid_recall"):
            pass
        with span("rag.answer"):
            with span("tool.calculator"):
                pass
        with span("agent.tool_loop"):
            pass
    finally:
        reset_trace_context(token)

    types = {c["name"]: c["as_type"] for c in fake.calls}
    assert types["rag.hybrid_recall"] == "retriever"
    assert types["rag.answer"] == "span"
    assert types["tool.calculator"] == "tool"
    assert types["agent.tool_loop"] == "agent"


def test_usage_version_and_metadata_are_mapped(fake, tracer) -> None:
    token = _with_context("req-usage")
    try:
        with span("llm.chat", model="fake-model") as s:
            s.set(prompt_tokens=11, completion_tokens=7, hit_count=3)
    finally:
        reset_trace_context(token)

    call = fake.calls[0]
    update = fake.observations[0].updates[0]
    assert call["as_type"] == "generation"
    assert call["model"] == "fake-model"
    assert update["usage_details"] == {"input_tokens": 11, "output_tokens": 7}
    assert update["model"] == "fake-model"
    assert update["version"] == "w11-v1"
    assert update["level"] == "DEFAULT"
    md = update["metadata"]
    assert md["user_id"] == 7
    assert md["feature"] == "rag"
    assert md["hit_count"] == 3
    assert md["external_request_id"] == "req-usage"
    assert md["langfuse_trace_id"] == langfuse_trace_id("req-usage")
    assert md["duration_ms"] is not None
    assert "prompt_tokens" not in md  # 已提升到专用字段，不重复塞 metadata


def test_sensitive_fields_never_reach_sdk(fake, tracer) -> None:
    token = _with_context()
    try:
        with span("llm.chat", model="fake-model") as s:
            s.set(
                content="用户问了什么",
                api_key="sk-should-not-leak",
                arguments="工具参数原文",
                prompt_tokens=3,
            )
    finally:
        reset_trace_context(token)

    payload = json.dumps(
        {"calls": fake.calls, "updates": [o.updates for o in fake.observations]},
        ensure_ascii=False,
    )
    assert "用户问了什么" not in payload
    assert "sk-should-not-leak" not in payload
    assert "工具参数原文" not in payload
    assert fake.observations[0].updates[0]["usage_details"] == {
        "input_tokens": 3,
        "output_tokens": 0,
    }


def test_events_only_report_names(fake, tracer) -> None:
    token = _with_context()
    try:
        with span("llm.chat") as s:
            s.event("retry", reason="上游错误里可能带回 prompt 或密钥")
    finally:
        reset_trace_context(token)

    md = fake.observations[0].updates[0]["metadata"]
    assert md["events"] == ["retry"]
    assert "上游错误里可能带回" not in json.dumps(md, ensure_ascii=False)


def test_error_span_maps_to_error_level_without_message(fake, tracer) -> None:
    token = _with_context()
    try:
        with pytest.raises(ValueError):
            with span("boom"):
                raise ValueError("内部细节：不该出现在云端")
    finally:
        reset_trace_context(token)

    update = fake.observations[0].updates[0]
    assert update["level"] == "ERROR"
    assert update["status_message"] == "ValueError"
    assert "内部细节" not in json.dumps(update, ensure_ascii=False)
    assert fake.observations[0].ended


def test_sdk_start_failure_does_not_break_business(fake, tracer) -> None:
    fake.fail_start = True
    with span("llm.chat") as s:
        s.set(prompt_tokens=5)
    assert s.span.duration_ms is not None  # span 照常收尾
    assert fake.calls == []


def test_sdk_update_failure_does_not_break_business(fake, tracer) -> None:
    fake.fail_update = True
    with span("llm.chat") as s:
        s.set(prompt_tokens=5)
    assert fake.calls and fake.observations[0].updates == []
    # update 失败仍要 end，避免 SDK 里留悬挂 span
    assert fake.observations[0].ended
    assert s.span.duration_ms is not None


def test_close_flushes_and_shuts_down(fake, tracer) -> None:
    tracer.close()
    assert fake.flush_count == 1
    assert fake.shutdown_count == 1


def test_shutdown_tracer_is_safe_for_noop() -> None:
    reset_tracer()
    shutdown_tracer()  # noop 没有 close，不应抛错


def test_http_request_reaches_langfuse_backend(
    client: TestClient, fake: FakeLangfuseClient
) -> None:
    """真 HTTP：中间件根 span 也要能到 Langfuse，且 request id 对齐。"""
    configure_tracer("langfuse", client=fake)
    resp = client.get("/api/v1/health", headers={"X-Request-Id": "smoke-req-1"})
    assert resp.status_code == 200

    root_call = next(c for c in fake.calls if c["name"] == "http.request")
    assert root_call["trace_context"]["trace_id"] == langfuse_trace_id("smoke-req-1")
    update = fake.observations[0].updates[0]
    assert update["metadata"]["status_code"] == 200
    assert update["metadata"]["path"] == "/api/v1/health"
    assert update["metadata"]["external_request_id"] == "smoke-req-1"
