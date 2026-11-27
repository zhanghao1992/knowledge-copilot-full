"""第 8 周工具调用的 LLM 客户端：裸 AsyncOpenAI + tools 参数。

分层位置：services 层，只被 tool_loop.py 调用；它负责「把消息和工具说明书发给模型、
把返回的 tool_calls 解析成内部结构」，不负责执行工具、也不负责循环。

为什么单独建一个客户端而不改 W5 的 LLMClient.chat()：
W5 的 chat 契约是纯文本进、纯文本出，chat/rag 两处的 134 个测试都依赖它。工具调用
需要多传 tools/tool_choice、返回结构也不同，硬塞进原方法会波及所有旧代码。这里另开
一个 Protocol（≈ TS interface），路由用新的依赖注入，测试换新的假实现，旧链路零改动。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from openai import AsyncOpenAI

from app.core.config import settings
from app.services.llm import _map_openai_error  # 复用 W5 的错误分类，不重复造轮子


@dataclass(frozen=True)
class ToolCall:
    """模型产出的一条「调用意图」，还没执行。

    arguments 保留原始 JSON 字符串：解析与校验是执行层（tools.execute_tool）的职责，
    这里刻意不提前 json.loads，才能把「模型给了坏 JSON」当成可观测的错误场景。
    """

    id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class ToolLLMResult:
    """一次带 tools 的模型响应。

    content 与 tool_calls 二选一为主：有 tool_calls 表示模型还要继续做事，
    没有则表示这是最终自然语言答案。token 用量逐轮累加，供接口回显。
    """

    content: str
    tool_calls: list[ToolCall]
    prompt_tokens: int
    completion_tokens: int
    model: str


class ToolCallingLLM(Protocol):
    """工具循环对 LLM 的唯一依赖形状；真实实现与测试假实现都满足它。"""

    async def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        temperature: float = 0.0,
    ) -> ToolLLMResult: ...


class OpenAIToolCallingLLM:
    """真实实现：和 W5 同一个 AsyncOpenAI，只是这次多传 tools/tool_choice。"""

    def __init__(self, client: AsyncOpenAI | None = None) -> None:
        # 与 W5 同款占位 key：构造期不因空 key 抛错，真请求时由服务端返 401
        self._client = client or AsyncOpenAI(
            api_key=settings.llm_api_key or "missing-api-key",
            base_url=settings.llm_base_url,
            timeout=30.0,
        )

    async def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        temperature: float = 0.0,
    ) -> ToolLLMResult:
        """发起一次带工具清单的补全调用；异常统一翻译成 AppError 错误信封。

        本周不做 W5 那套指数退避：工具循环本身就是多次调用，再叠一层重试会让
        「一次请求最多调几次模型」失去上界；重试策略留到 W11 观测周统一处理。
        """

        try:
            resp = await self._client.chat.completions.create(
                model=settings.llm_model,
                messages=messages,
                tools=tools,
                tool_choice="auto",  # auto=模型自己决定要不要调；也可强制某工具
                temperature=temperature,
            )
        except Exception as exc:
            raise _map_openai_error(exc) from exc

        choice = resp.choices[0]
        raw_calls = choice.message.tool_calls or []
        calls = [
            ToolCall(id=c.id, name=c.function.name, arguments=c.function.arguments)
            for c in raw_calls
        ]
        return ToolLLMResult(
            content=choice.message.content or "",
            tool_calls=calls,
            prompt_tokens=resp.usage.prompt_tokens if resp.usage else 0,
            completion_tokens=resp.usage.completion_tokens if resp.usage else 0,
            model=resp.model,
        )


# 进程级单例（连接池复用）。测试通过 dependency_overrides 替换 get_tool_llm。
_tool_client_singleton: OpenAIToolCallingLLM | None = None


def get_tool_llm() -> ToolCallingLLM:
    """FastAPI 依赖：返回工具调用客户端；测试换成 FakeToolCallingLLM。"""

    global _tool_client_singleton
    if _tool_client_singleton is None:
        _tool_client_singleton = OpenAIToolCallingLLM()
    return _tool_client_singleton
