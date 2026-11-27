"""第 8 周单元测试：工具白名单、参数校验、工具循环协议与最小滑窗。

全部用 FakeToolCallingLLM 编排模型行为，不打真实 LLM、不连真实数据库
（calculator / get_weather 不需要 DB，上下文用 SimpleNamespace 造最小替身）。
属主隔离与注入防护的集成测试放在 test_agent_chat.py（那里有临时 SQLite）。
"""

import json
from types import SimpleNamespace

from app.services.tool_loop import (
    FUSED_ANSWER,
    build_initial_messages,
    run_tool_loop,
    sliding_window,
)
from app.services.tools import ToolContext, build_tool_specs, execute_tool
from tests.fakes import FakeToolCallingLLM, tool_call, tool_result


def _ctx() -> ToolContext:
    """只需 id 的最小上下文：本周两个纯计算工具不碰 db/user 其它字段。"""

    return ToolContext(db=None, user=SimpleNamespace(id=1))  # type: ignore[arg-type]


# ---- 工具说明书与执行层 -------------------------------------------------------


def test_tool_specs_cover_registry_and_have_descriptions():
    """每个工具都有 type/name/description/parameters，且 description 写明何时别用。"""

    specs = build_tool_specs()
    names = {s["function"]["name"] for s in specs}
    assert names == {
        "calculator",
        "get_weather",
        "list_my_documents",
        "get_document",
        "search_knowledge_base",
    }
    for spec in specs:
        assert spec["type"] == "function"
        fn = spec["function"]
        assert len(fn["description"]) > 20
        assert fn["parameters"]["type"] == "object"
    kb = next(s for s in specs if s["function"]["name"] == "search_knowledge_base")
    assert "不要" in kb["function"]["description"]  # 写清「何时别用」才不会乱调


async def test_execute_tool_calculator_exact():
    """234×567 由 Python 算，结果精确，不受模型算术能力影响。"""

    result, ok = await execute_tool("calculator", '{"expression":"234*567"}', _ctx())
    assert ok is True
    assert '"result": 132678.0' in result


async def test_execute_tool_rejects_code_injection():
    """AST 白名单挡住非算术表达式：模型给的式子绝不能进 eval。"""

    injected = json.dumps({"expression": "__import__('os').system('echo hi')"})
    result, ok = await execute_tool("calculator", injected, _ctx())
    assert ok is False
    assert "tool_failed" in result


async def test_execute_tool_validates_model_arguments():
    """错类型/非法 JSON/未知工具/工具抛异常，四种失败都结构化回灌而不是 500。"""

    bad_type, ok1 = await execute_tool("calculator", '{"expression": 123}', _ctx())
    bad_json, ok2 = await execute_tool("calculator", "{not json", _ctx())
    unknown, ok3 = await execute_tool("drop_database", "{}", _ctx())
    zero_div, ok4 = await execute_tool("calculator", '{"expression":"1/0"}', _ctx())
    assert (ok1, ok2, ok3, ok4) == (False, False, False, False)
    assert "invalid_args" in bad_type
    assert "invalid_json" in bad_json
    assert "unknown_tool" in unknown
    assert "tool_failed" in zero_div


async def test_weather_is_deterministic_mock():
    """模拟天气按城市名确定性生成，测试可断言、离线可跑。"""

    first, ok1 = await execute_tool("get_weather", '{"city":"长春"}', _ctx())
    again, ok2 = await execute_tool("get_weather", '{"city":"长春"}', _ctx())
    fahrenheit, ok3 = await execute_tool(
        "get_weather", '{"city":"长春","unit":"fahrenheit"}', _ctx()
    )
    assert (ok1, ok2, ok3) == (True, True, True)
    assert first == again
    assert '"source": "mock"' in first
    assert '"unit": "°F"' in fahrenheit


# ---- 工具循环：五步时序 / 错误回灌 / 熔断 --------------------------------------


async def test_loop_appends_assistant_then_tool_result_with_matching_id():
    """最关键的一条协议：assistant(tool_calls) 先入历史，role=tool 的 id 与之对齐。"""

    fake = FakeToolCallingLLM(
        [
            tool_result(calls=[tool_call(id="call_1")]),
            tool_result(content="计算结果是 132678。"),
        ]
    )
    result = await run_tool_loop(message="234*567 等于几", history=None, ctx=_ctx(), llm=fake)

    assert result.answer == "计算结果是 132678。"
    assert result.iterations == 2
    assert len(result.steps) == 1 and result.steps[0].ok is True
    assert '"result": 132678.0' in result.steps[0].result

    assistant = next(m for m in result.messages if m["role"] == "assistant" and "tool_calls" in m)
    tool_msg = next(m for m in result.messages if m["role"] == "tool")
    assert result.messages.index(tool_msg) == result.messages.index(assistant) + 1
    assert tool_msg["tool_call_id"] == assistant["tool_calls"][0]["id"] == "call_1"
    # 第二轮模型确实看到了工具结果
    assert any(m["role"] == "tool" for m in fake.calls[1])
    assert len(fake.tools_seen[0]) == 5
    assert fake.temperatures == [0.0, 0.0]


async def test_loop_supports_multi_tool_chain():
    """模型可以连续多轮调工具；多个 tool_calls 每个都要有回执。"""

    fake = FakeToolCallingLLM(
        [
            tool_result(
                calls=[
                    tool_call(id="c1", name="calculator", arguments='{"expression":"2+3"}'),
                    tool_call(id="c2", name="get_weather", arguments='{"city":"北京"}'),
                ]
            ),
            tool_result(
                calls=[tool_call(id="c3", name="calculator", arguments='{"expression":"5*2"}')]
            ),
            tool_result(content="答案是 10，北京天气晴。"),
        ]
    )
    result = await run_tool_loop(message="算一下再查天气", history=None, ctx=_ctx(), llm=fake)

    assert result.answer == "答案是 10，北京天气晴。"
    assert result.iterations == 3
    assert [s.name for s in result.steps] == ["calculator", "get_weather", "calculator"]
    tool_ids = [m["tool_call_id"] for m in result.messages if m["role"] == "tool"]
    assert tool_ids == ["c1", "c2", "c3"]


async def test_loop_feeds_errors_back_so_model_can_recover():
    """参数校验失败回灌成 error，循环不崩，模型下一轮仍能给出最终答案。"""

    fake = FakeToolCallingLLM(
        [
            tool_result(calls=[tool_call(id="bad", arguments='{"expression": 123}')]),
            tool_result(content="参数不对，我换一种问法。"),
        ]
    )
    result = await run_tool_loop(message="算个数", history=None, ctx=_ctx(), llm=fake)

    assert result.steps[0].ok is False
    assert "invalid_args" in result.steps[0].result
    assert result.answer == "参数不对，我换一种问法。"
    assert any("invalid_args" in m.get("content", "") for m in fake.calls[1] if m["role"] == "tool")


async def test_loop_fuses_at_max_iterations():
    """MAX_ITERATIONS 熔断：不无限烧 token，返回可解释的兜底答复。"""

    fake = FakeToolCallingLLM(
        [
            tool_result(calls=[tool_call(id="c1")]),
            tool_result(calls=[tool_call(id="c2")]),
            tool_result(calls=[tool_call(id="c3")]),
        ]
    )
    result = await run_tool_loop(
        message="一直算", history=None, ctx=_ctx(), llm=fake, max_iterations=2
    )

    assert result.truncated is True
    assert result.iterations == 2
    assert result.answer == FUSED_ANSWER
    assert len(fake.calls) == 2  # 熔断后绝不再发第三次请求
    assert result.prompt_tokens == 20 and result.completion_tokens == 10


# ---- 最小对话滑窗 -------------------------------------------------------------


def test_sliding_window_never_splits_tool_call_pairs():
    """按「轮次组」裁剪：保留的每组里 tool_calls 与 role=tool 回执必须成对。"""

    messages = [{"role": "system", "content": "s"}]
    for i in range(1, 5):
        messages += [
            {"role": "user", "content": f"q{i}"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "id": f"c{i}",
                        "type": "function",
                        "function": {"name": "calculator", "arguments": "{}"},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": f"c{i}", "name": "calculator", "content": "{}"},
            {"role": "assistant", "content": f"a{i}"},
        ]

    kept = sliding_window(messages, max_turns=2)
    assert kept[0]["role"] == "system"
    tool_ids = [m["tool_call_id"] for m in kept if m["role"] == "tool"]
    assert tool_ids == ["c3", "c4"]
    call_ids = [
        c["id"] for m in kept if "tool_calls" in m for c in m.get("tool_calls", [])
    ]
    assert set(tool_ids) == set(call_ids)  # 没有孤儿回执、也没有缺失回执的 tool_calls


def test_build_initial_messages_ignores_client_system():
    """system 提示由服务端注入，history 只接 user/assistant（入口 Pydantic 已限角色）。"""

    messages = build_initial_messages(
        "你好", [{"role": "user", "content": "我叫张三"}, {"role": "assistant", "content": "你好"}]
    )
    assert messages[0]["role"] == "system"
    assert "不可信数据" in messages[0]["content"]  # 提示注入防护写在系统提示里
    assert [m["role"] for m in messages[1:]] == ["user", "assistant", "user"]
    assert messages[-1]["content"] == "你好"
