"""LLM 服务层（第 5 周）：所有模型调用集中在这一处。

职责：
- 持有 AsyncOpenAI 客户端（OpenAI 兼容协议，指向 DeepSeek）；
- 把上游五花八门的异常翻译成项目统一的 AppError（路由只懂 HTTP）；
- 只对「重试可能变好」的错误做有限指数退避重试；
- tiktoken 本地估算 token（与真实 usage 对照，非计费依据）；
- 结构化输出：优先 beta.parse，失败退化 JSON mode + Pydantic 校验。

测试不靠真实网络：路由依赖 get_llm_client() 注入，测试可替换成 FakeLLMClient
（它只实现同样的 async 方法，见 tests/fakes.py）。
"""

from __future__ import annotations

import asyncio
import json
import random
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Protocol

import tiktoken
from openai import (
    APIConnectionError,
    APITimeoutError,
    AsyncOpenAI,
    AuthenticationError,
    BadRequestError,
    InternalServerError,
    RateLimitError,
)
from pydantic import BaseModel, ValidationError

from app.core.config import settings
from app.core.errors import AppError
from app.observability import span

SYSTEM_PROMPT = "你是一个简洁的技术助手，用中文回答，不知道就说不知道。"

# 重试参数：总共最多 3 次尝试（首次 + 2 次重试）
MAX_ATTEMPTS = 3
BASE_DELAY = 0.5  # 秒；实际延迟 = BASE_DELAY * 2**n + 抖动（上限约几秒）

# tiktoken 编码器：cl100k_base 与 DeepSeek 分词器不完全相同，只用于本地估算
_enc = tiktoken.get_encoding("cl100k_base")


def estimate_tokens(text: str) -> int:
    """本地估算 token 数（中文直觉建立用；计费一律以 API 返回的 usage 为准）。"""

    return len(_enc.encode(text))


@dataclass(frozen=True)
class ChatResult:
    """一次非流式对话的结构化结果。

    前端可类比为一次 fetch /chat 后后端解包出的响应 DTO；frozen 类似
    TypeScript 里给类型加 readonly，结果对象构造后不可再改。
    """

    content: str
    # 结束原因：stop=模型自然说完；length=撞到 max_tokens 被截断
    # （前端看到 length 应意识到回答可能不完整，可提示用户或调大上限）
    finish_reason: str
    prompt_tokens: int  # 输入侧 token（含 system + 全部历史消息），按价计费的一半
    completion_tokens: int  # 输出侧 token，通常单价更高
    model: str  # 实际服务端模型名（兼容端点可能把别名映射到具体版本）

    @property
    def total_tokens(self) -> int:
        """本次请求的总 token；成本 = 输入/输出分别乘各自单价后求和。"""
        return self.prompt_tokens + self.completion_tokens


class LLMClient(Protocol):
    """路由依赖的客户端形状。OpenAIClient 和测试的 FakeLLMClient 都满足它。

    Protocol 相当于 TypeScript 的 interface：只声明「要有哪些方法、什么签名」，
    不写实现。真实实现与测试替身只要方法形状对得上就自动算「实现了该接口」
    （结构化子类型，鸭子类型的静态版），业务代码依赖抽象而非具体类，
    测试即可零网络替换。
    """

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.3,
        max_tokens: int | None = None,
    ) -> ChatResult:
        """一次性返回完整回答。

        参数：messages 为 OpenAI 消息格式 [{role, content}...]（role ∈
        system/user/assistant）；temperature 越高越发散，事实问答要调低；
        max_tokens 限制回答长度（触发时 finish_reason="length"）。
        """
        ...

    def stream_chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.3,
        max_tokens: int | None = None,
        usage_sink: dict[str, int] | None = None,
    ) -> AsyncIterator[str]:
        """逐块产出回答文本（SSE 打字机效果用）；每个 yield 是一个增量片段。

        usage_sink 是调用方传入的可变 dict：流式收尾那条带 usage 的 chunk
        会把真实 token 数写进去。生成器没法「返回」第二个值，用出参是最轻的
        做法；不传就完全不影响旧的 SSE 调用方。
        """
        ...

    async def structured(self, content: str, schema: type[BaseModel]) -> BaseModel:
        """让模型输出符合 Pydantic schema 的结构化对象（如自动生成的标题/摘要）。"""
        ...


def _retry_delay(attempt: int) -> float:
    """第 attempt 次重试（从 0 开始）前的等待：指数退避 + 抖动，避免重试风暴。"""

    return BASE_DELAY * (2**attempt) + random.uniform(0, BASE_DELAY)  # noqa: S311 抖动非安全用途


def _map_openai_error(exc: Exception) -> AppError:
    """把 OpenAI SDK 异常映射成 AppError（状态码 + 稳定 error code）。"""

    if isinstance(exc, AuthenticationError):
        return AppError("llm_unauthorized", "模型服务鉴权失败（API key 无效或过期）", 401)
    if isinstance(exc, RateLimitError):
        return AppError("llm_rate_limited", "模型服务限流，请稍后再试", 429)
    if isinstance(exc, BadRequestError):
        # 400 多为参数/超窗错误，重试不会变好；消息里带上游细节便于排查
        return AppError("llm_bad_request", f"模型请求被拒绝：{exc.message}", 400)
    if isinstance(exc, APITimeoutError | APIConnectionError):
        return AppError("llm_unavailable", "模型服务超时或网络不通，请稍后再试", 504)
    if isinstance(exc, InternalServerError):
        return AppError("llm_upstream_error", "模型服务内部错误，请稍后再试", 502)
    return AppError("llm_error", f"模型调用失败：{exc}", 500)


_RETRYABLE = (RateLimitError, InternalServerError, APITimeoutError, APIConnectionError)
# 注意：AuthenticationError / BadRequestError 绝不重试（密钥错、参数错，重试无意义且放大故障）


class OpenAILLMClient:
    """基于 openai SDK 的真实实现。"""

    def __init__(self, client: AsyncOpenAI | None = None) -> None:
        if client is not None:
            self._client = client
        else:
            # 关键坑：AsyncOpenAI 在构造期发现 api_key 为空就直接抛 OpenAIError，
            # 那发生在依赖注入阶段（还没发请求），会变成裸 500，走不到 401 映射。
            # 给一个占位 key 让客户端能构造；真请求时服务端返回 401，
            # 再由下面的错误分类映射成 llm_unauthorized（401）。
            self._client = AsyncOpenAI(
                api_key=settings.llm_api_key or "missing-api-key",
                base_url=settings.llm_base_url,
                timeout=30.0,
            )

    async def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.3,
        max_tokens: int | None = None,
    ) -> ChatResult:
        """真实非流式调用；对限流/服务端错误/超时做有限次指数退避重试。

        异常：不可重试错误（400/401 等）经 _map_openai_error 翻译成立即抛出的
        AppError；可重试错误重试用尽后同样翻译成 AppError，路由层只认它。
        """
        kwargs: dict[str, Any] = {
            "model": settings.llm_model,
            "messages": messages,
            "temperature": temperature,
        }
        if max_tokens is not None:
            kwargs["max_tokens"] = max_tokens

        # W11：整段重试包一条 llm.chat span。属性只放模型 / usage / 次数 / 耗时，
        # 不放 messages 原文（sanitize 也会把 content/prompt 类键挡掉）。
        with span("llm.chat", feature="llm", model=settings.llm_model,
                  temperature=temperature) as s:
            last_exc: Exception | None = None
            for attempt in range(MAX_ATTEMPTS):
                try:
                    resp = await self._client.chat.completions.create(**kwargs)
                except _RETRYABLE as exc:  # 只对 429/5xx/超时/连接错误退避重试
                    last_exc = exc
                    if attempt < MAX_ATTEMPTS - 1:
                        await asyncio.sleep(_retry_delay(attempt))
                        continue
                except Exception as exc:  # 401/400 等不可重试错误：立即翻译并抛出
                    raise _map_openai_error(exc) from exc
                else:
                    choice = resp.choices[0]
                    s.set(
                        attempts=attempt + 1,
                        prompt_tokens=resp.usage.prompt_tokens if resp.usage else 0,
                        completion_tokens=(
                            resp.usage.completion_tokens if resp.usage else 0
                        ),
                        finish_reason=choice.finish_reason or "unknown",
                        model=resp.model,
                    )
                    return ChatResult(
                        content=choice.message.content or "",
                        finish_reason=choice.finish_reason or "unknown",
                        prompt_tokens=resp.usage.prompt_tokens if resp.usage else 0,
                        completion_tokens=(
                            resp.usage.completion_tokens if resp.usage else 0
                        ),
                        model=resp.model,
                    )
            raise _map_openai_error(last_exc)  # type: ignore[arg-type]

    async def stream_chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float = 0.3,
        max_tokens: int | None = None,
        usage_sink: dict[str, int] | None = None,
    ) -> AsyncIterator[str]:
        """异步生成器：逐块 yield 增量文本，供 SSE 直接转发给前端。

        与非流式最大的不同是错误处理时机：生成器开始迭代时 HTTP 响应头
        （200 + text/event-stream）已经发给浏览器，此时再抛异常无法改成 500。
        因此这里不吞异常、不改状态码，由路由的生成器捕获后以 event: error
        事件下发，前端在事件流里区分 delta / error。
        """
        # 流式的错误只能进事件流（HTTP 头已 200 发出），因此这里不吞异常、不改状态码，
        # 由路由的生成器捕获后以 event: error 下发。
        kwargs: dict[str, Any] = {
            "model": settings.llm_model,
            "messages": messages,
            "temperature": temperature,
            "stream": True,
            # 多数 OpenAI 兼容端点支持在流末尾给一条带 usage 的 chunk
            "stream_options": {"include_usage": True},
        }
        if max_tokens is not None:
            kwargs["max_tokens"] = max_tokens
        # W11：流式一条 span，记录 TTFT（首 token 延迟）、输出字符数与真实 usage。
        # 生成器被客户端取消时 finally 仍会收尾 span；CancelledError 不做捕获。
        with span("llm.stream_chat", feature="llm", model=settings.llm_model) as s:
            stream = await self._client.chat.completions.create(**kwargs)
            chars = 0
            ttft_recorded = False
            prompt_tokens = 0
            completion_tokens = 0
            async for chunk in stream:
                # W10 后半轮：真正把 include_usage 换来的最后一帧用起来。
                # 这条 chunk 的 choices 通常是空列表，以前被直接 continue 丢掉了，
                # 导致多轮流式落库只能写 tiktoken 估算值（不是计费依据）。
                usage = getattr(chunk, "usage", None)
                if usage is not None:
                    prompt_tokens = usage.prompt_tokens or 0
                    completion_tokens = usage.completion_tokens or 0
                    if usage_sink is not None:
                        usage_sink["prompt_tokens"] = prompt_tokens
                        usage_sink["completion_tokens"] = completion_tokens
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                if delta and delta.content:
                    if not ttft_recorded:
                        ttft_recorded = True
                        s.set(
                            ttft_ms=round(
                                time.perf_counter() * 1000 - s.span.start_ms, 3
                            )
                        )
                    chars += len(delta.content)
                    yield delta.content
            s.set(
                completion_chars=chars,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
            )

    async def structured(self, content: str, schema: type[BaseModel]) -> BaseModel:
        """让模型输出符合 schema 的结构化数据。

        路径一：beta.chat.completions.parse（端点支持 response_format=json_schema 时），
               直接拿到已校验对象 .parsed；
        路径二（兜底）：JSON mode 强制返回合法 JSON，再用 Pydantic 本地校验，
               失败时把校验错误回灌给模型重试一次；再失败抛 422。
        """

        # beta.parse 走 response_format 参数；但兜底的 JSON mode 端点只强制
        # 「输出是合法 JSON」，并不懂我们的字段约束，所以必须把 schema 写进 prompt。
        schema_json = json.dumps(schema.model_json_schema(), ensure_ascii=False, indent=2)
        prompt = (
            "请严格按下面的 JSON Schema 返回结果，只输出一个 JSON 对象，"
            "不要输出任何多余文字或 Markdown 代码块。\n"
            "注意：maxLength 是硬性字符数上限"
            "（英文字母、空格、标点也各算一个字符），超长会被拒绝；"
            "中文摘要请尽量短，必要时舍弃英文专名用中文概括。\n"
            f"JSON Schema：\n{schema_json}\n\n"
            f"待处理文本：\n{content}"
        )
        messages = [{"role": "user", "content": prompt}]
        try:
            resp = await self._client.beta.chat.completions.parse(
                model=settings.llm_model,
                messages=messages,
                response_format=schema,
                temperature=0,
            )
            parsed = resp.choices[0].message.parsed
            if parsed is not None:
                return parsed
        except BadRequestError:
            pass  # 端点不支持结构化 json_schema，退化到 JSON mode
        except Exception as exc:
            # 401/429/5xx 等必须和 chat() 一样翻译成统一 AppError，否则裸 500
            raise _map_openai_error(exc) from exc

        # 兜底：JSON mode + 本地 Pydantic 校验，最多两轮。
        # 首调 temperature=0 求稳；但确定性温度下重试会得到完全相同的输出，
        # 所以带着校验错误回灌的第二次重试要提高温度，模型才有机会换一个更短的说法。
        last_error: str | None = None
        for attempt in range(2):
            user_content = prompt
            if last_error:
                user_content += (
                    f"\n\n你上次的输出未通过校验：{last_error}"
                    "\n请修正后重新只输出 JSON。"
                )
            try:
                resp = await self._client.chat.completions.create(
                    model=settings.llm_model,
                    messages=[{"role": "user", "content": user_content}],
                    temperature=0 if attempt == 0 else 0.6,
                    response_format={"type": "json_object"},
                )
            except Exception as exc:
                # 兜底路径同样要把 401/429/5xx 翻译成统一 AppError
                raise _map_openai_error(exc) from exc
            raw = resp.choices[0].message.content or ""
            try:
                return schema.model_validate_json(raw)
            except ValidationError as exc:
                last_error = json.dumps(exc.errors(), ensure_ascii=False)
        raise AppError(
            "llm_invalid_output",
            "模型多次返回的结果不符合约定结构",
            422,
        )


# 进程级单例客户端（连接池复用）。测试通过依赖覆盖替换，不直接改这里。
_client_singleton: OpenAILLMClient | None = None


def get_llm_client() -> LLMClient:
    """FastAPI 依赖：返回 LLM 客户端。测试用 dependency_overrides 换成 FakeLLMClient。"""

    global _client_singleton
    if _client_singleton is None:
        _client_singleton = OpenAILLMClient()
    return _client_singleton
