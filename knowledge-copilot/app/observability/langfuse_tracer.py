"""第 12 周：Langfuse 云观测后端（实现 W11 预留的 Tracer 接口）。

设计约定：
- **业务代码零改动**：`Tracer` Protocol 仍只有 `start` / `finish`，本类靠
  `span_id` 把 W11 的 `Span` 记录与 SDK observation 一一对应；
- **父子关系对齐**：Langfuse/OTel 自己生成 observation id，所以子 span 的
  `trace_context.parent_span_id` 必须查「父 observation 的 id」，不能直接填
  我们内部的 span_id，否则云端父子树会断；
- **绝不外传内容**：只上报已 `sanitize()` 的标量属性，events 只报名称不带参数，
  异常只报类型不报 message；prompt / 文档 / 工具参数 / 输出原文一律不进 SDK；
- **观测不能拖垮业务**：SDK 的任何异常都吞掉并告警，span 照常收尾。
  注意这与「配置选了 langfuse 却没实现时明确报错」不冲突——那种错误发生在
  `configure_tracer()` 启动阶段，必须 fail fast。

SDK 版本：langfuse 5.x（OTel 原生，上报 /api/public/otel/v1/traces）。
凭据只从 settings（APP_LANGFUSE_* 环境变量）读，不写文件、不进 git、不进 CI。
"""

from __future__ import annotations

import hashlib
import logging
from typing import Any, Protocol

from app.core.config import settings
from app.observability.tracing import Span, SpanHandle, _new_span

logger = logging.getLogger("copilot.tracing.langfuse")

# 这些字段在 Langfuse 里有专门的位置，不重复塞进 metadata。
_PROMOTED_FIELDS = frozenset(
    {"model", "prompt_version", "prompt_tokens", "completion_tokens", "error_type"}
)
_HEX = frozenset("0123456789abcdef")


def langfuse_trace_id(request_id: str) -> str:
    """把任意 X-Request-Id 映射成 W3C 32 位小写 hex trace id。

    同一个请求 id 永远得到同一个值（sha256 前 32 位），用户拿着报障时给的
    X-Request-Id 就能稳定反查云端 trace；原始 id 仍会作为 metadata 一起上报。
    已经是合法 W3C trace id 时原样保留，便于跨服务透传。
    """
    if len(request_id) == 32 and all(c in _HEX for c in request_id):
        return request_id
    return hashlib.sha256(request_id.encode("utf-8")).hexdigest()[:32]


def _as_type(name: str) -> str:
    """按 span 名选 Langfuse observation 类型，UI 上才能分开展示耗时与成本。"""
    if name.startswith("llm."):
        return "generation"  # 有 model / usage_details 面板
    if name.startswith("tool."):
        return "tool"
    if name.startswith("agent."):
        return "agent"
    if name == "rag.hybrid_recall":
        return "retriever"
    return "span"


class LangfuseClient(Protocol):
    """只依赖 SDK 的这三个能力：离线测试可注入假件，不触网、不需要 key。"""

    def start_observation(self, **kwargs: Any) -> Any: ...

    def flush(self) -> None: ...

    def shutdown(self) -> None: ...


class LangfuseTracer:
    """W11 Span → Langfuse observation 的适配器。"""

    def __init__(self, client: LangfuseClient) -> None:
        self._client = client
        # 内部 span_id → SDK observation / SDK observation id
        self._observations: dict[str, Any] = {}
        self._observation_ids: dict[str, str] = {}

    def start(self, name: str, attributes: dict[str, Any] | None = None) -> SpanHandle:
        # 复用 W11 的构造逻辑：它负责 ContextVar 父子栈、请求上下文与脱敏。
        handle = _new_span(self, name, attributes)
        record = handle.span
        try:
            trace_context: dict[str, str] = {
                "trace_id": langfuse_trace_id(record.trace_id)
            }
            if record.parent_span_id:
                parent_id = self._observation_ids.get(record.parent_span_id)
                if parent_id:
                    trace_context["parent_span_id"] = parent_id

            as_type = _as_type(name)
            kwargs: dict[str, Any] = {
                "name": name,
                "as_type": as_type,
                "trace_context": trace_context,
            }
            model = record.attributes.get("model")
            if as_type == "generation" and isinstance(model, str):
                kwargs["model"] = model

            obs = self._client.start_observation(**kwargs)
            self._observations[record.span_id] = obs
            # SDK 自己生成 16-hex id；子 span 要挂到这个 id 下，不能用内部 span_id。
            self._observation_ids[record.span_id] = str(
                getattr(obs, "id", record.span_id)
            )
        except Exception:
            logger.warning(
                "Langfuse start_observation 失败：本条 span 不上报，业务不受影响",
                exc_info=True,
            )
        return handle

    def finish(self, span: Span) -> None:
        obs = self._observations.pop(span.span_id, None)
        self._observation_ids.pop(span.span_id, None)
        if obs is None:
            return  # start 阶段 SDK 已失败，直接跳过
        try:
            attrs = span.attributes
            metadata = {k: v for k, v in attrs.items() if k not in _PROMOTED_FIELDS}
            # 云端 trace_id 是 hash 后的值，把原始请求 id 与云端 id 都放进 metadata，
            # 用户按任一 id 都能对上；duration_ms 保留 W11 口径便于两边对照。
            metadata["external_request_id"] = span.trace_id
            metadata["langfuse_trace_id"] = langfuse_trace_id(span.trace_id)
            metadata["duration_ms"] = span.duration_ms
            if span.events:
                metadata["events"] = [e.get("name", "") for e in span.events]

            update: dict[str, Any] = {
                "metadata": metadata,
                "level": "ERROR" if span.status == "error" else "DEFAULT",
            }
            if span.status == "error":
                # 只带异常类型，绝不带 message（上游错误可能回显 prompt / 密钥）
                update["status_message"] = str(attrs.get("error_type", "error"))
            if isinstance(attrs.get("model"), str):
                update["model"] = attrs["model"]
            if isinstance(attrs.get("prompt_version"), str):
                update["version"] = attrs["prompt_version"]
            if _as_type(span.name) == "generation":
                usage = {
                    k: attrs[k]
                    for k in ("prompt_tokens", "completion_tokens")
                    if isinstance(attrs.get(k), int)
                }
                if usage:
                    update["usage_details"] = {
                        "input_tokens": usage.get("prompt_tokens", 0),
                        "output_tokens": usage.get("completion_tokens", 0),
                    }
            try:
                obs.update(**update)
            except Exception:
                logger.warning(
                    "Langfuse observation 属性更新失败：改用默认属性上报",
                    exc_info=True,
                )
            # update 失败也要 end：否则 SDK 里会留一条永不导出的悬挂 span。
            try:
                obs.end()
            except Exception:
                logger.warning(
                    "Langfuse observation 结束失败：本条不上报，业务不受影响",
                    exc_info=True,
                )
        except Exception:
            logger.warning(
                "Langfuse observation 组装失败：本条不上报，业务不受影响",
                exc_info=True,
            )

    def close(self) -> None:
        """应用退出时冲刷缓冲；SDK 的 shutdown 内部也会 flush。"""
        for method in (self._client.flush, self._client.shutdown):
            try:
                method()
            except Exception:
                logger.warning("Langfuse 关闭阶段出错（忽略）", exc_info=True)
        self._observations.clear()
        self._observation_ids.clear()


def build_langfuse_client() -> LangfuseClient:
    """按配置构造真实 SDK client；缺 key / 缺 SDK 一律明确报错，不静默降级。"""
    if not settings.langfuse_public_key or not settings.langfuse_secret_key:
        raise RuntimeError(
            "tracing_backend=langfuse 但缺少凭据：请设置 APP_LANGFUSE_PUBLIC_KEY "
            "与 APP_LANGFUSE_SECRET_KEY（云控制台 Settings → API Keys），"
            "或把 APP_TRACING_BACKEND 改回 noop"
        )
    try:
        from langfuse import Langfuse
    except ImportError as exc:
        raise RuntimeError(
            "未安装 Langfuse SDK：先执行 uv add 'langfuse>=5,<6'"
        ) from exc
    return Langfuse(
        public_key=settings.langfuse_public_key,
        secret_key=settings.langfuse_secret_key,
        base_url=settings.langfuse_host,
        sample_rate=settings.langfuse_sample_rate,
        environment=settings.environment,
    )
