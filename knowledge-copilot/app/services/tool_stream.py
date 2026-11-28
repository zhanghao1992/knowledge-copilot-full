"""第 10 周流式工具调用客户端：裸 AsyncOpenAI 的 `stream=True` + tools。

分层位置：services 层，上接 graph_agent 的 agent 节点，下接 OpenAI 兼容端点。
它只做一件事：把「一次带工具清单的模型调用」从「等完整响应」改成「边收边吐」，
**不参与工具执行、不参与图的编排、不碰数据库**。

为什么不能直接用 W5 的 `LLMClient.stream_chat`：那个方法只吐纯文本 delta，
拿不到 tool_calls；而 W8 的 `OpenAIToolCallingLLM.chat_with_tools` 是完整响应，
没有增量。Function Calling 的流式响应有个额外难点——工具参数 `arguments` 是
**逐片到达**的 JSON 字符串，必须按 `index` 累积拼回完整 JSON，否则会把
`{"expression":"2+2"}` 截成 `{"expression":"2` 导致校验失败。

与 W8 的关系：本模块产出的是同一个 `ToolLLMResult`（最终帧），因此 W9 图的
agent 节点可以把流式与非流式两条路径收敛到同一个后续逻辑，工具执行层零改动。
W9 的 `ainvoke` 路径仍然走非流式客户端，173 个旧测试一行不用改。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Protocol

from openai import AsyncOpenAI

from app.core.config import settings
from app.services.llm import _map_openai_error  # 复用 W5 错误分类，保持一致的错误码
from app.services.tool_client import ToolCall, ToolLLMResult

__all__ = [
    "OpenAIStreamingToolLLM",
    "StreamingToolLLM",
    "ToolStreamEvent",
    "get_stream_tool_llm",
]


@dataclass(frozen=True)
class ToolStreamEvent:
    """流式响应的一帧：`delta` 是文本增量，`result` 只在最后一帧出现。

    为什么不拆成两个类型：async generator 只能 yield 一种类型，用「可选字段」
    表达「过程帧 / 终止帧」比抛特殊异常更好读，前端 SSE 的 token/done 也是同一套路。
    """

    delta: str = ""
    result: ToolLLMResult | None = None


class StreamingToolLLM(Protocol):
    """agent 节点对流式 LLM 的依赖形状；真实实现与测试假件都满足它。"""

    def stream_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        temperature: float = 0.0,
    ) -> AsyncIterator[ToolStreamEvent]: ...


@dataclass
class _ToolCallFragment:
    """累积一个工具调用的分片；index 由 OpenAI 流式协议给出，不保证按序到达。"""

    id: str = ""
    name: str = ""
    arguments: str = ""


class OpenAIStreamingToolLLM:
    """真实实现：`stream=True` 逐块读，文本增量立刻吐，工具调用最后拼完整。

    断连取消：当客户端 AbortController 触发时，FastAPI 会取消本生成器所在的
    asyncio 任务，`async for chunk in stream` 收到 CancelledError 并向上传播，
    OpenAI SDK 会关闭底层 HTTP 流 —— 这才是「真正停止烧 token」。若只是前端
    停止读取而后端继续 `ainvoke`，模型会把整段答案生成完，钱照花（课程坑 3）。
    """

    def __init__(self, client: AsyncOpenAI | None = None) -> None:
        self._client = client or AsyncOpenAI(
            api_key=settings.llm_api_key or "missing-api-key",
            base_url=settings.llm_base_url,
            timeout=60.0,
        )

    async def stream_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        temperature: float = 0.0,
    ) -> AsyncIterator[ToolStreamEvent]:
        """发起流式补全：先吐 N 个 token 帧，最后吐一个带完整 ToolLLMResult 的帧。

        异常统一翻译成 AppError（复用 W5 分类），由上层 SSE 生成器转成
        `event: error`；流式已开始后不能改 HTTP 状态码，所以这里绝不抛 HTTPException。
        """

        try:
            stream = await self._client.chat.completions.create(
                model=settings.llm_model,
                messages=messages,
                tools=tools,
                tool_choice="auto",
                temperature=temperature,
                stream=True,
                # 让最后一个 chunk 带 usage：W11 观测与成本评估需要，W5 已用过同款开关。
                stream_options={"include_usage": True},
            )
        except Exception as exc:
            raise _map_openai_error(exc) from exc

        content_parts: list[str] = []
        fragments: dict[int, _ToolCallFragment] = {}
        prompt_tokens = 0
        completion_tokens = 0
        model = settings.llm_model

        try:
            async for chunk in stream:
                # usage chunk 的 choices 是空列表，但带整体 token 统计（最后一个块）。
                if getattr(chunk, "usage", None):
                    prompt_tokens = chunk.usage.prompt_tokens or 0
                    completion_tokens = chunk.usage.completion_tokens or 0
                if getattr(chunk, "model", None):
                    model = chunk.model
                if not chunk.choices:
                    continue

                delta = chunk.choices[0].delta
                # 文本增量：模型决定调工具时 content 通常为空，此时不吐 token 帧。
                text = getattr(delta, "content", None) or ""
                if text:
                    content_parts.append(text)
                    yield ToolStreamEvent(delta=text)

                # 工具调用分片：id/name 只在首片给，arguments 每片追加一小截。
                # 必须用 index 归并，不能按到达顺序 append —— 多工具并行时同一
                # index 的片段会交错，直接 append 会把两个函数的参数拼成一团。
                for piece in getattr(delta, "tool_calls", None) or []:
                    idx = piece.index or 0
                    slot = fragments.setdefault(idx, _ToolCallFragment())
                    if getattr(piece, "id", None):
                        slot.id += piece.id
                    fn = getattr(piece, "function", None)
                    if fn is None:
                        continue
                    if getattr(fn, "name", None):
                        slot.name += fn.name
                    if getattr(fn, "arguments", None):
                        slot.arguments += fn.arguments
        except Exception as exc:
            # 流中途断线/超时：错误分类后由上层转成 event: error。
            raise _map_openai_error(exc) from exc

        calls = [
            ToolCall(id=f.id, name=f.name, arguments=f.arguments)
            for _, f in sorted(fragments.items())
        ]
        result = ToolLLMResult(
            content="".join(content_parts),
            tool_calls=calls,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            model=model,
        )
        # 终止帧：delta 为空，result 非空。agent 节点据此写 state 里的消息。
        yield ToolStreamEvent(result=result)


_stream_singleton: OpenAIStreamingToolLLM | None = None


def get_stream_tool_llm() -> StreamingToolLLM:
    """FastAPI 依赖：返回流式工具客户端；测试用 dependency_overrides 换假件。

    与 W8 的 get_tool_llm 分开注册，好处是非流式 /graph/chat 与流式
    /graph/chat/stream 能各自替换假件，互不干扰。
    """

    global _stream_singleton
    if _stream_singleton is None:
        _stream_singleton = OpenAIStreamingToolLLM()
    return _stream_singleton
