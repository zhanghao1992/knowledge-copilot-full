"""第 11 周：可插拔链路追踪；第 12 周接入 Langfuse 云。

W11 交付「接口 + 可观测行为」；W12 在 app/observability/langfuse_tracer.py
实现了 Tracer.start/finish 到 Langfuse observation 的适配，业务代码一行未改
——这正是 Protocol 的价值。默认仍是 noop，只有显式把 APP_TRACING_BACKEND
设为 langfuse 且配好云凭据才上报；缺 key / 缺 SDK 明确报错，绝不静默降级。

覆盖的 span：http.request（中间件根）→ rag.answer / rag.hybrid_recall /
llm.chat / llm.stream_chat / agent.tool_loop / tool.<name>。
每条 span 只带「可统计、不含内容」的属性：模型名、token 数、命中数、耗时、
TTFT、错误类型、user_id / feature / prompt_version / request_id。
**绝不记录** prompt 原文、文档片段、工具参数、模型输出、密钥——见 _sanitize。

contextvars 而不是全局字典：async 下同一进程有并发请求，thread-local 也不够
（await 会换协程）；ContextVar 会随 task 复制，天然做到「一请求一条 trace」。
"""

from __future__ import annotations

import functools
import logging
import time
import uuid
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from typing import Any, Protocol, TypeVar, cast

from app.core.config import settings

logger = logging.getLogger("copilot.tracing")

# 键名精确命中即丢弃：这些都是可能携带用户原文 / 密钥 / PII 的字段。
_BLOCKED_EXACT = frozenset(
    {
        "prompt",
        "content",
        "text",
        "query",
        "question",
        "answer",
        "messages",
        "message",
        "api_key",
        "secret",
        "password",
        "token",
        "authorization",
        "snippet",
        "arguments",
        "result",
        "embedding",
        "document",
        "body",
        "raw",
    }
)
# 这些子串出现在键名里也一律丢弃（如 llm_api_key、access_token、user_password）。
_BLOCKED_SUBSTR = ("api_key", "apikey", "secret", "password", "authorization", "token")
# W12 修正 W11 的脱敏误杀：token **计数**是统计指标，不是凭据。
# 之前笼统按 "token" 子串拦截，llm.chat 里 set(prompt_tokens=...) 全被丢掉，
# 结果 Langfuse 的 usage_details 永远是空、成本看板没有数据。
# 只放行整数白名单键，字符串值仍走原有拦截，避免有人借白名单塞密钥。
_METRIC_EXACT = frozenset(
    {"prompt_tokens", "completion_tokens", "total_tokens"}
)
_MAX_STRING = 120

# 从返回值里只挑这些标量做统计字段（dict 与 dataclass 都支持）。
_RESULT_FIELDS = (
    "hit_count",
    "sources_count",
    "prompt_tokens",
    "completion_tokens",
    "model",
    "finish_reason",
    "truncated",
    "iterations",
)


@dataclass(frozen=True)
class TraceContext:
    """一次请求的追踪上下文；随 ContextVar 在异步调用链里传递。"""

    request_id: str = ""
    user_id: int | None = None
    feature: str = ""
    prompt_version: str = field(default_factory=lambda: settings.prompt_version)


@dataclass
class Span:
    """一条已完成的观测记录（结构对齐 OpenTelemetry / Langfuse 的 span 概念）。"""

    trace_id: str
    span_id: str
    parent_span_id: str | None
    name: str
    start_ms: float
    end_ms: float | None = None
    duration_ms: float | None = None
    status: str = "ok"
    attributes: dict[str, Any] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        """导出成可 JSON 序列化的字典（内存后端 / 未来的上报都用它）。"""
        return {
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "parent_span_id": self.parent_span_id,
            "name": self.name,
            "duration_ms": self.duration_ms,
            "status": self.status,
            "attributes": self.attributes,
            "events": self.events,
        }


# B039：ContextVar 的 default 不要放对象实例（哪怕 frozen dataclass），
# 用 None 占位，读取时再构造默认值；每个请求仍然拿到独立的不可变上下文。
_trace_context: ContextVar[TraceContext | None] = ContextVar(
    "trace_context", default=None
)
# 注解写成变量注解（配合 from __future__ import annotations）避免前向引用求值；
# 右侧不传泛型参数，否则模块导入时 SpanHandle 还没定义。
_current_span: ContextVar[SpanHandle | None] = ContextVar("current_span", default=None)


def get_trace_context() -> TraceContext:
    """读当前请求的 trace 上下文（没设置时返回全空默认值）。"""
    return _trace_context.get() or TraceContext()


def set_trace_context(**updates: Any) -> Token[TraceContext | None]:
    """合并式设置上下文，返回 token 供 finally 精确回滚（不污染后续请求）。"""
    current = _trace_context.get() or TraceContext()
    allowed = {"request_id", "user_id", "feature", "prompt_version"}
    data = {**current.__dict__, **{k: v for k, v in updates.items() if k in allowed}}
    return _trace_context.set(TraceContext(**data))


def reset_trace_context(token: Token[TraceContext | None]) -> None:
    """回滚上下文；跨 task 复制的 token 可能失效，静默忽略即可。"""
    try:
        _trace_context.reset(token)
    except ValueError:
        pass


def current_span() -> SpanHandle | None:
    """业务代码想补记属性时用；没有活跃 span 返回 None（默认 noop 也不报错）。"""
    return _current_span.get()


def sanitize(attributes: dict[str, Any]) -> dict[str, Any]:
    """脱敏 + 类型收敛：只留标量，超长字符串换成长度，内容类键名一律丢弃。

    这是 tracing 的安全边界：哪怕将来有人在 span(prompt=...) 里手滑传了原文，
    也不会写进日志 / 上报到第三方平台。
    """
    safe: dict[str, Any] = {}
    for key, value in attributes.items():
        low = key.lower()
        if (
            low in _METRIC_EXACT
            and isinstance(value, int)
            and not isinstance(value, bool)
        ):
            safe[key] = value
            continue
        if low in _BLOCKED_EXACT or any(word in low for word in _BLOCKED_SUBSTR):
            continue
        if value is None or isinstance(value, bool | int | float):
            safe[key] = value
        elif isinstance(value, str):
            safe[key] = value if len(value) <= _MAX_STRING else f"<{len(value)} chars>"
        else:
            safe[key] = type(value).__name__
    return safe


class SpanHandle:
    """start() 返回的句柄：业务用它补属性/记事件，end() 由 span() 保证调用。"""

    def __init__(self, tracer: Tracer, span: Span, token: Token[SpanHandle | None]):
        self.span = span
        self._tracer = tracer
        self._token = token

    def set(self, **attributes: Any) -> None:
        self.span.attributes.update(sanitize(attributes))

    def event(self, name: str, **attributes: Any) -> None:
        self.span.events.append(
            {
                "name": name,
                "at_ms": round(time.perf_counter() * 1000 - self.span.start_ms, 3),
                **sanitize(attributes),
            }
        )

    def fail(self, exc: BaseException) -> None:
        """只记异常类型，不记 message（上游错误里可能带回 prompt / 密钥）。"""
        self.span.status = "error"
        self.span.attributes["error_type"] = type(exc).__name__

    def end(self) -> None:
        if self.span.end_ms is not None:
            return  # 幂等：异常路径与 finally 都可能调到
        now = time.perf_counter() * 1000
        self.span.end_ms = now
        self.span.duration_ms = round(now - self.span.start_ms, 3)
        self._tracer.finish(self.span)
        try:
            _current_span.reset(self._token)
        except ValueError:
            pass


class Tracer(Protocol):
    """可插拔后端契约：noop / memory / LangfuseTracer 都实现这两个方法。"""

    def start(self, name: str, attributes: dict[str, Any] | None = None) -> SpanHandle:
        ...

    def finish(self, span: Span) -> None:
        ...


def _new_span(
    tracer: Tracer, name: str, attributes: dict[str, Any] | None
) -> SpanHandle:
    """构造 span：继承父 span 的 trace_id / 请求上下文，并把自己设为当前 span。"""
    parent = _current_span.get()
    ctx = get_trace_context()
    trace_id = parent.span.trace_id if parent else (ctx.request_id or uuid.uuid4().hex)
    context_attrs = {
        "user_id": ctx.user_id,
        "feature": ctx.feature,
        "prompt_version": ctx.prompt_version,
        "request_id": ctx.request_id,
    }
    record = Span(
        trace_id=trace_id,
        span_id=uuid.uuid4().hex[:16],
        parent_span_id=parent.span.span_id if parent else None,
        name=name,
        start_ms=time.perf_counter() * 1000,
        attributes=sanitize({**context_attrs, **(attributes or {})}),
    )
    token = _current_span.set(None)  # 先占位，下面用真实句柄替换
    handle = SpanHandle(tracer, record, token)
    _current_span.set(handle)
    return handle


class NoopTracer:
    """默认后端：只保证 API 形状，不保存任何数据（零存储、零上报）。"""

    def start(self, name: str, attributes: dict[str, Any] | None = None) -> SpanHandle:
        return _new_span(self, name, attributes)

    def finish(self, span: Span) -> None:
        return None


class InMemoryTracer:
    """本地/测试后端：把 span 留在进程内，可 export() 出来断言链路结构。"""

    def __init__(self) -> None:
        self.spans: list[Span] = []

    def start(self, name: str, attributes: dict[str, Any] | None = None) -> SpanHandle:
        return _new_span(self, name, attributes)

    def finish(self, span: Span) -> None:
        self.spans.append(span)

    def export(self) -> list[dict[str, Any]]:
        return [s.as_dict() for s in self.spans]

    def clear(self) -> None:
        self.spans.clear()


_tracer: Tracer = NoopTracer()


def configure_tracer(
    backend: str | None = None, *, client: Any | None = None
) -> Tracer:
    """按配置切换后端；`client` 仅供离线测试注入 Langfuse 假件。

    选了 langfuse 但缺凭据 / 缺 SDK 时**明确报错**，不静默降级成 noop。
    """
    global _tracer
    name = backend or settings.tracing_backend
    if name == "noop":
        _tracer = NoopTracer()
    elif name == "memory":
        _tracer = InMemoryTracer()
    elif name == "langfuse":
        # 局部导入避免与 langfuse_tracer（它要复用 _new_span）形成模块级循环。
        from app.observability.langfuse_tracer import (
            LangfuseTracer,
            build_langfuse_client,
        )

        _tracer = LangfuseTracer(
            client if client is not None else build_langfuse_client()
        )
    else:
        raise ValueError(f"未知的 tracing 后端：{name}")
    return _tracer


def shutdown_tracer() -> None:
    """应用退出时冲刷有缓冲的后端（Langfuse）；noop / memory 无需处理。"""
    close = getattr(_tracer, "close", None)
    if not callable(close):
        return
    try:
        close()
    except Exception:
        logger.warning("tracing 后端关闭失败（忽略）", exc_info=True)


def get_tracer() -> Tracer:
    return _tracer


def reset_tracer() -> None:
    """测试隔离用：恢复默认 noop，避免上一个用例的 memory 数据串味。"""
    global _tracer
    _tracer = NoopTracer()


@contextmanager
def span(name: str, **attributes: Any) -> Iterator[SpanHandle]:
    """同步上下文管理器：正常结束记 ok，异常记 error 并保证 end()。

    故意只捕获 Exception：CancelledError 属于 BaseException（W10 的教训），
    断连取消必须继续向上传播，但 finally 仍会把 span 收尾。
    """
    handle = get_tracer().start(name, attributes)
    try:
        yield handle
    except Exception as exc:
        handle.fail(exc)
        raise
    finally:
        handle.end()


def _record_result(handle: SpanHandle, result: Any) -> None:
    """从返回值里挑白名单标量补记统计字段，绝不整体 dump 结果对象。"""
    if isinstance(result, dict):
        values = {k: result.get(k) for k in _RESULT_FIELDS}
        if isinstance(result.get("sources"), list):
            values["sources_count"] = len(result["sources"])
    else:
        values = {k: getattr(result, k, None) for k in _RESULT_FIELDS}
    handle.set(**{k: v for k, v in values.items() if v is not None})


F = TypeVar("F", bound=Callable[..., Awaitable[Any]])


def traced(name: str, **static: Any):
    """异步函数装饰器：整段包一层 span，避免改造有多个 early return 的函数。"""

    def deco(fn: F) -> F:
        @functools.wraps(fn)
        async def wrapper(*args: Any, **kwargs: Any) -> Any:
            with span(name, **static) as s:
                result = await fn(*args, **kwargs)
                _record_result(s, result)
                return result

        return cast(F, wrapper)

    return deco
