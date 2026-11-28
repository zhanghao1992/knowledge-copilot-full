"""第 10 周 SSE 协议与流式客户端单测：帧格式、分片累积、事件映射。

全部离线：不打真实 LLM、不需要网络；用 SimpleNamespace 模拟 OpenAI 的流式 chunk，
验证「工具参数 arguments 按 index 累积」这个最容易写错的协议细节。
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.services import sse
from app.services.sse import interrupt_payload, map_node_update
from app.services.tool_stream import OpenAIStreamingToolLLM, ToolStreamEvent


def _parse_frame(frame: str) -> tuple[str, dict]:
    """把一个 SSE 帧反解成 (event, data)，顺带断言帧格式合规。"""

    assert frame.endswith("\n\n"), "事件必须以空行结束，否则前端 buffer 会一直攒着"
    lines = frame.strip("\n").split("\n")
    assert len(lines) == 2, "本周协议规定 data 单行 JSON"
    assert lines[0].startswith("event: ")
    assert lines[1].startswith("data: ")
    return lines[0][7:], json.loads(lines[1][6:])


class TestSseFrames:
    """帧是协议，格式错一个字符前端就解析不了，所以逐字段钉住。"""

    def test_token_frame_keeps_chinese_and_newline_escaped(self):
        event, data = _parse_frame(sse.token_frame("根据\n资料"))
        assert event == sse.EVENT_TOKEN
        assert data == {"delta": "根据\n资料"}
        # 中文不能被 \u 转义；真实换行必须转义成 \\n，否则会把 SSE 帧撑成多行
        assert "根据" in sse.token_frame("根据\n资料")
        assert "根据\\n资料" in sse.token_frame("根据\n资料")
        assert "\\u" not in sse.token_frame("根据")

    def test_all_seven_event_names(self):
        frames = [
            sse.meta_frame("u1:abc", model="m"),
            sse.token_frame("x"),
            sse.sources_frame([{"index": 1, "snippet": "s"}]),
            sse.tool_frame(node="agent", status="running", iteration=1),
            sse.interrupt_frame({"type": "confirm", "title": "确认?"}, "u1:abc"),
            sse.error_frame("upstream_timeout", "超时"),
            sse.done_frame(finish_reason="stop", prompt_tokens=1, completion_tokens=2),
        ]
        names = [_parse_frame(f)[0] for f in frames]
        assert names == [
            "meta", "token", "sources", "tool", "interrupt", "error", "done"
        ]

    def test_meta_carries_thread_id_for_resume(self):
        _, data = _parse_frame(sse.meta_frame("u1:abc", model="m", resumed=True))
        # 前端拿这个 id 去 resume；丢了就等于换了新 thread（课程坑 9）
        assert data == {"thread_id": "u1:abc", "model": "m", "resumed": True}

    def test_interrupt_frame_merges_payload_and_thread(self):
        _, data = _parse_frame(
            sse.interrupt_frame({"type": "confirm", "title": "确认删除?"}, "u1:abc")
        )
        assert data["type"] == "confirm" and data["thread_id"] == "u1:abc"

    def test_done_frame_usage_and_steps(self):
        _, data = _parse_frame(
            sse.done_frame(
                finish_reason="interrupted",
                prompt_tokens=10,
                completion_tokens=5,
                iterations=2,
                steps=[{"iteration": 1, "node": "agent", "detail": "ok"}],
            )
        )
        assert data["finish_reason"] == "interrupted"
        assert data["usage"] == {"prompt_tokens": 10, "completion_tokens": 5}
        assert data["iterations"] == 2 and len(data["steps"]) == 1

    def test_tool_frame_omits_absent_optional_fields(self):
        _, data = _parse_frame(sse.tool_frame(node="agent", status="done", iteration=1))
        assert "tool" not in data and data["detail"] == ""


class TestMapping:
    """updates / interrupt 到事件的映射，覆盖 LangGraph 1.2 的真实容器形状。"""

    def test_map_node_update_emits_step_and_error(self):
        frames = map_node_update(
            "agent",
            {"steps": [{"iteration": 1, "node": "agent", "detail": "调用失败"}],
             "error": "模型挂了"},
            0,
        )
        events = [_parse_frame(f) for f in frames]
        assert events[0][0] == "tool" and events[0][1]["detail"] == "调用失败"
        # 节点把异常写进 state.error 时，错误必须进事件流，不能变成 HTTP 500
        assert events[1] == ("error", {"code": "graph_node_error", "message": "模型挂了"})

    def test_interrupt_payload_handles_object_tuple(self):
        # astream 的 __interrupt__ 是 tuple[Interrupt]，值挂在 .value 上
        interrupts = (SimpleNamespace(value={"type": "confirm", "title": "确认?"}),)
        assert interrupt_payload(interrupts) == {"type": "confirm", "title": "确认?"}
        assert interrupt_payload([]) is None
        assert interrupt_payload((SimpleNamespace(value="纯文本"),)) == {"value": "纯文本"}


def _chunk(*, content=None, tool_calls=None, usage=None, model="fake-model"):
    """造一个 OpenAI 流式 chunk（choices 为空表示 usage-only 的收尾块）。"""

    delta = SimpleNamespace(content=content, tool_calls=tool_calls or [])
    choice = SimpleNamespace(delta=delta)
    return SimpleNamespace(
        choices=[] if content is None and not tool_calls else [choice],
        usage=usage,
        model=model,
    )


def _tool_piece(index, *, id=None, name=None, arguments=None):
    return SimpleNamespace(
        index=index,
        id=id,
        function=SimpleNamespace(name=name, arguments=arguments),
    )


class _FakeAsyncOpenAI:
    """最小 AsyncOpenAI 替身：只实现 chat.completions.create 的异步流式返回。"""

    def __init__(self, chunks: list) -> None:
        self.chunks = chunks
        self.kwargs: dict = {}

    @property
    def chat(self):
        return self

    @property
    def completions(self):
        return self

    async def create(self, **kwargs):
        self.kwargs = kwargs

        async def gen():
            for c in self.chunks:
                yield c

        return gen()


class TestStreamingToolClient:
    """流式 tool_calls 的 arguments 是分片到达的，必须按 index 拼回完整 JSON。"""

    @pytest.mark.asyncio
    async def test_arguments_fragments_are_merged_by_index(self):
        client = _FakeAsyncOpenAI(
            [
                _chunk(content="我"),
                _chunk(tool_calls=[_tool_piece(0, id="c1", name="calculator",
                                               arguments='{"expr')]),
                _chunk(tool_calls=[_tool_piece(0, arguments='ession":"2+2"}')]),
                _chunk(content="来算一下"),
                _chunk(usage=SimpleNamespace(prompt_tokens=12, completion_tokens=7)),
            ]
        )
        llm = OpenAIStreamingToolLLM(client=client)  # type: ignore[arg-type]
        events = [e async for e in llm.stream_with_tools([{"role": "user", "content": "hi"}], [])]

        deltas = [e.delta for e in events if e.delta]
        assert "".join(deltas) == "我来算一下"
        finals = [e.result for e in events if e.result is not None]
        assert len(finals) == 1
        result = finals[0]
        assert len(result.tool_calls) == 1
        assert result.tool_calls[0].id == "c1"
        assert result.tool_calls[0].name == "calculator"
        assert json.loads(result.tool_calls[0].arguments) == {"expression": "2+2"}
        assert result.prompt_tokens == 12 and result.completion_tokens == 7
        assert client.kwargs["stream"] is True
        assert client.kwargs["stream_options"] == {"include_usage": True}

    @pytest.mark.asyncio
    async def test_interleaved_multi_tool_fragments_stay_separate(self):
        """多工具并行时同一 index 的片段交错，不能按到达顺序 append。"""

        client = _FakeAsyncOpenAI(
            [
                _chunk(tool_calls=[
                    _tool_piece(0, id="a", name="calculator", arguments='{"expression":'),
                    _tool_piece(1, id="b", name="get_weather", arguments='{"city":'),
                ]),
                _chunk(tool_calls=[_tool_piece(0, arguments='"1+1"}')]),
                _chunk(tool_calls=[_tool_piece(1, arguments='"长春"}')]),
            ]
        )
        llm = OpenAIStreamingToolLLM(client=client)  # type: ignore[arg-type]
        events = [e async for e in llm.stream_with_tools([], [])]
        calls = [e.result.tool_calls for e in events if e.result is not None][0]
        assert [(c.name, json.loads(c.arguments)) for c in calls] == [
            ("calculator", {"expression": "1+1"}),
            ("get_weather", {"city": "长春"}),
        ]

    @pytest.mark.asyncio
    async def test_final_event_is_always_last(self):
        client = _FakeAsyncOpenAI([_chunk(content="答案")])
        llm = OpenAIStreamingToolLLM(client=client)  # type: ignore[arg-type]
        events = [e async for e in llm.stream_with_tools([], [])]
        assert isinstance(events[-1], ToolStreamEvent)
        assert events[-1].result is not None
        assert all(e.result is None for e in events[:-1])
