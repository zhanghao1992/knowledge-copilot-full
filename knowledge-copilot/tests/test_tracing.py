"""第 11 周：可插拔 tracing 的离线测试（不发真实请求、零费用）。

重点验证三件事：① span 父子层级与请求上下文；② 脱敏边界——原文/密钥绝不进
可导出数据；③ 未配置好的后端要「明确报错」而不是静默降级成 noop。
W12 的 Langfuse 云适配在 test_langfuse_tracer.py 里用假 client 单独覆盖。
"""

import json

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.observability import (
    InMemoryTracer,
    NoopTracer,
    configure_tracer,
    get_trace_context,
    get_tracer,
    reset_trace_context,
    reset_tracer,
    sanitize,
    set_trace_context,
    span,
    traced,
)


@pytest.fixture(autouse=True)
def _isolate_tracer():
    """每个用例前后都恢复默认 noop，避免 memory 数据串到别的测试。"""
    reset_tracer()
    yield
    reset_tracer()


@pytest.fixture
def trace_context():
    token = set_trace_context(request_id="req-1", user_id=7, feature="rag")
    yield
    reset_trace_context(token)


def test_default_backend_is_noop() -> None:
    assert isinstance(get_tracer(), NoopTracer)
    assert get_trace_context().request_id == ""


def test_memory_tracer_records_hierarchy_and_context(trace_context) -> None:
    tracer = configure_tracer("memory")
    assert isinstance(tracer, InMemoryTracer)
    with span("root", path="/api/v1/rag") as root:
        root.set(status_code=200)
        with span("child") as child:
            child.set(hit_count=3)

    rows = tracer.export()
    assert [r["name"] for r in rows] == ["child", "root"]  # 按 end 顺序入账
    child_row, root_row = rows
    assert child_row["trace_id"] == root_row["trace_id"] == "req-1"
    assert child_row["parent_span_id"] == root_row["span_id"]
    assert root_row["parent_span_id"] is None
    assert child_row["attributes"]["user_id"] == 7
    assert child_row["attributes"]["feature"] == "rag"
    assert child_row["attributes"]["hit_count"] == 3
    assert root_row["attributes"]["status_code"] == 200
    assert all(r["duration_ms"] is not None and r["duration_ms"] >= 0 for r in rows)
    assert all(r["status"] == "ok" for r in rows)


def test_sanitize_blocks_sensitive_and_coerces_types() -> None:
    safe = sanitize(
        {
            "content": "用户原文不该上报",
            "prompt": "系统提示词",
            "api_key": "sk-should-not-leak",
            "llm_api_key": "sk-should-not-leak-2",
            "access_token": "Bearer abc",
            "question": "问题原文",
            "prompt_version": "w11-v1",  # 白名单：版本要留，原文不要
            "hit_count": 4,
            "long_text": "x" * 200,
            "nested": {"a": 1},
        }
    )
    assert "content" not in safe and "api_key" not in safe
    assert "llm_api_key" not in safe and "access_token" not in safe
    assert "question" not in safe and "prompt" not in safe
    assert safe["prompt_version"] == "w11-v1"
    assert safe["hit_count"] == 4
    assert safe["long_text"] == "<200 chars>"
    assert safe["nested"] == "dict"


def test_token_counts_survive_sanitize_but_credentials_do_not() -> None:
    """W12 回归：usage 计数不能被 "token" 脱敏规则误杀，凭据仍要挡住。"""
    safe = sanitize(
        {
            "prompt_tokens": 12,
            "completion_tokens": 7,
            "total_tokens": 19,
            "access_token": "Bearer abc",
            "llm_api_key": "sk-leak",
            "completion_tokens_label": "含 token 子串的自由文本",
        }
    )
    assert safe["prompt_tokens"] == 12
    assert safe["completion_tokens"] == 7
    assert safe["total_tokens"] == 19
    assert "access_token" not in safe and "llm_api_key" not in safe
    assert "completion_tokens_label" not in safe
    # 字符串值冒充计数也不能借白名单放行
    assert "prompt_tokens" not in sanitize({"prompt_tokens": "sk-fake"})


def test_export_contains_no_prompt_or_key(trace_context) -> None:
    tracer = configure_tracer("memory")
    with span("llm.chat") as s:
        s.set(content="用户问了什么", api_key="ark-secret-value", model="fake-model")
        s.event("retry", reason="上游返回 429 secret-detail")
    payload = json.dumps(tracer.export(), ensure_ascii=False)
    assert "用户问了什么" not in payload
    assert "ark-secret-value" not in payload
    assert "fake-model" in payload


def test_exception_marks_error_and_still_ends_span(trace_context) -> None:
    tracer = configure_tracer("memory")
    with pytest.raises(ValueError):
        with span("boom"):
            raise ValueError("内部细节：不该出现在 trace 里")
    row = tracer.export()[0]
    assert row["status"] == "error"
    assert row["attributes"]["error_type"] == "ValueError"
    assert row["duration_ms"] is not None
    assert "内部细节" not in json.dumps(row, ensure_ascii=False)


def test_langfuse_backend_requires_credentials(monkeypatch) -> None:
    """W12：选了 langfuse 但没配 key，启动期明确报错且不污染现有后端。"""
    monkeypatch.setattr(settings, "langfuse_public_key", "")
    monkeypatch.setattr(settings, "langfuse_secret_key", "")
    with pytest.raises(RuntimeError, match="缺少凭据"):
        configure_tracer("langfuse")
    assert isinstance(get_tracer(), NoopTracer)


def test_unknown_backend_is_rejected() -> None:
    with pytest.raises(ValueError, match="未知的 tracing 后端"):
        configure_tracer("something-else")


async def _fake_operation():
    return {
        "hit_count": 3,
        "sources": [{"doc_id": 1}, {"doc_id": 2}],
        "model": "fake-model",
        "content": "不该上报的回答原文",
    }


@pytest.mark.asyncio
async def test_traced_decorator_records_only_whitelisted_result_fields() -> None:
    tracer = configure_tracer("memory")
    wrapped = traced("demo.operation", feature="demo")(_fake_operation)
    result = await wrapped()
    assert result["hit_count"] == 3
    row = tracer.export()[0]
    assert row["name"] == "demo.operation"
    assert row["attributes"]["hit_count"] == 3
    assert row["attributes"]["sources_count"] == 2
    assert row["attributes"]["model"] == "fake-model"


def test_http_root_span_and_request_id_are_consistent(client: TestClient) -> None:
    """真 HTTP：中间件根 span + X-Request-Id / 响应体 / trace_id 三处同值。"""
    tracer = configure_tracer("memory")
    resp = client.get("/api/v1/health", headers={"X-Request-Id": "trace-fixed-id"})
    assert resp.status_code == 200
    assert resp.headers["X-Request-Id"] == "trace-fixed-id"
    assert resp.json()["request_id"] == "trace-fixed-id"

    roots = [r for r in tracer.export() if r["name"] == "http.request"]
    assert len(roots) == 1
    assert roots[0]["attributes"]["request_id"] == "trace-fixed-id"
    assert roots[0]["attributes"]["status_code"] == 200
    assert roots[0]["attributes"]["path"] == "/api/v1/health"
    assert roots[0]["parent_span_id"] is None


def test_generated_request_id_is_shared_between_header_and_body(
    client: TestClient,
) -> None:
    """没传 header 时也不能各生成一份：中间件生成，路由依赖复用。"""
    resp = client.get("/api/v1/health")
    assert resp.json()["request_id"] == resp.headers["X-Request-Id"]
