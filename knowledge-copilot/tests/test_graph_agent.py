"""第 9 周状态图单测：条件边、add_messages、checkpoint 跨实例恢复、interrupt 审批。

全部用 FakeToolCallingLLM + InMemorySaver / 临时 sqlite 文件，不打真实 LLM、
不连业务库；删除副作用用 monkeypatch 接管，专注验证「编排」而不是 W8 的工具实现
（工具本身的执行与参数校验已由 test_tool_loop.py 覆盖）。
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph.message import add_messages

from app import crud
from app.services.graph_agent import DELETE_TOOL_NAME, GraphDeps, GraphService
from app.services.graph_state import initial_state
from app.services.tools import ToolContext, execute_tool
from tests.fakes import FakeToolCallingLLM, tool_call, tool_result


def _deps(llm, *, user_id: int = 1, prefetch: bool = False, retriever=None) -> GraphDeps:
    """最小依赖：db 只在 confirm 节点的删除用到，那里由 monkeypatch 接管。"""

    return GraphDeps(
        llm=llm,
        ctx=ToolContext(db=None, user=SimpleNamespace(id=user_id)),  # type: ignore[arg-type]
        prefetch=prefetch,
        retriever=retriever,
    )


def _delete_args(doc_id: int = 7, **extra) -> str:
    return json.dumps({"doc_id": doc_id, "reason": "不需要了", **extra})


class BoomLLM:
    """一直抛异常的模型替身：验证节点把错误写进 state 而不是让请求变 500。"""

    async def chat_with_tools(self, messages, tools, *, temperature: float = 0.0):
        raise RuntimeError("upstream 429")


# ---- State 与 reducer --------------------------------------------------------


def test_messages_use_add_messages_reducer_not_overwrite():
    """课程坑 1：普通字段默认「后来者覆盖」，messages 必须显式声明追加 reducer。"""

    first = initial_state("你好", user_id=1)["messages"]
    merged = add_messages(first, [{"role": "assistant", "content": "嗨"}])
    assert len(merged) == 2
    assert merged[0].content == "你好" and merged[1].content == "嗨"


def test_initial_state_has_no_unserializable_objects():
    """checkpoint 每个节点边界都会序列化整个 state，db/session 绝不能进去。"""

    state = initial_state("hi", user_id=3)
    assert state["user_id"] == 3
    assert state["messages"] == [{"role": "user", "content": "hi"}]
    assert state["steps"] == [] and state["pending_action"] is None
    assert state["error"] is None and state["iterations"] == 0


# ---- 条件边 / ReAct 循环 / 协议配对 -------------------------------------------


async def test_graph_react_loop_keeps_tool_call_pairs_and_step_timeline():
    """agent ⇄ tools 的条件边真的会回环；过程记录按节点顺序追加成时间线。"""

    fake = FakeToolCallingLLM(
        [
            tool_result(calls=[tool_call(id="c1")]),
            tool_result(content="234×567 = 132678"),
        ]
    )
    result = await GraphService(InMemorySaver()).chat(
        deps=_deps(fake), thread_id="t-react", message="234*567 等于几"
    )

    assert result.status == "done" and result.answer == "234×567 = 132678"
    assert result.iterations == 2
    assert [s["node"] for s in result.steps] == ["retrieve", "agent", "tools", "agent"]
    # reducer 生效：第二轮模型看到 user → assistant(tool_calls) → role=tool 的完整配对
    second = fake.calls[1]
    assert [m["role"] for m in second[:4]] == ["system", "user", "assistant", "tool"]
    assert second[2]["tool_calls"][0]["id"] == second[3]["tool_call_id"] == "c1"
    assert "132678" in second[3]["content"]
    # W8 的 5 个工具 + 图新增的删除「申请」工具
    assert len(fake.tools_seen[0]) == 6
    names = {s["function"]["name"] for s in fake.tools_seen[0]}
    assert DELETE_TOOL_NAME in names


async def test_invalid_tool_args_are_fed_back_without_crashing_graph():
    """工具失败只回灌一条结构化错误，图继续跑，模型下一轮还能收尾。"""

    fake = FakeToolCallingLLM(
        [
            tool_result(calls=[tool_call(id="bad", arguments='{"expression": 123}')]),
            tool_result(content="参数不对，我换个问法。"),
        ]
    )
    result = await GraphService(InMemorySaver()).chat(
        deps=_deps(fake), thread_id="t-bad", message="算个数"
    )

    assert result.status == "done" and result.answer == "参数不对，我换个问法。"
    assert "calculator✗" in result.steps[2]["detail"]
    tool_msg = fake.calls[1][3]
    assert tool_msg["role"] == "tool" and "invalid_args" in tool_msg["content"]
    assert tool_msg["tool_call_id"] == "bad"


async def test_agent_node_converts_llm_exception_into_state_error():
    """课程 3.9：模型异常变成可解释的 state.error，条件边走 END，不抛 500。"""

    result = await GraphService(InMemorySaver()).chat(
        deps=_deps(BoomLLM()), thread_id="t-err", message="hi"
    )
    assert result.status == "done"
    assert result.error and "RuntimeError" in result.error
    assert "模型调用失败" in result.answer
    assert result.steps[1]["node"] == "agent"


async def test_delete_request_cannot_be_executed_by_w8_registry():
    """危险工具只在图里当「申请」存在，W8 白名单根本不认识它，绕不过审批。"""

    result, ok = await execute_tool(
        DELETE_TOOL_NAME, _delete_args(), _deps(FakeToolCallingLLM()).ctx
    )
    assert ok is False and "unknown_tool" in result


# ---- retrieve 节点：预取与降级 ------------------------------------------------


async def test_prefetch_chunks_enter_system_prompt():
    """prefetch 打开时命中片段进 system；默认短路，不强制每轮检索。"""

    async def retriever(query: str, owner_id: int) -> list[str]:
        return ["片段A", "片段B"]

    fake = FakeToolCallingLLM([tool_result(content="按资料回答。")])
    result = await GraphService(InMemorySaver()).chat(
        deps=_deps(fake, prefetch=True, retriever=retriever),
        thread_id="t-pre",
        message="年假怎么算",
    )
    assert result.status == "done"
    assert "片段A" in fake.calls[0][0]["content"]
    assert "命中 2 段" in result.steps[0]["detail"]


async def test_prefetch_failure_degrades_to_empty_context():
    """检索挂了不该拖垮整轮问答：降级成没资料，答案照常给出。"""

    async def broken(query: str, owner_id: int) -> list[str]:
        raise RuntimeError("chroma down")

    fake = FakeToolCallingLLM([tool_result(content="没有资料也能答。")])
    result = await GraphService(InMemorySaver()).chat(
        deps=_deps(fake, prefetch=True, retriever=broken),
        thread_id="t-degrade",
        message="hi",
    )
    assert result.status == "done" and result.answer == "没有资料也能答。"
    assert "降级" in result.steps[0]["detail"]
    assert "片段" not in fake.calls[0][0]["content"]


# ---- 两道熔断 ----------------------------------------------------------------


async def test_graph_fuses_friendly_at_max_rounds():
    """友好熔断：到达轮次上限时 agent 自己给终结答案，不再打模型。"""

    fake = FakeToolCallingLLM(
        [
            tool_result(calls=[tool_call(id="c1")]),
            tool_result(calls=[tool_call(id="c2")]),
            tool_result(calls=[tool_call(id="c3")]),
        ]
    )
    result = await GraphService(InMemorySaver()).chat(
        deps=_deps(fake), thread_id="t-fuse", message="一直算", max_rounds=2
    )
    assert "已达到本轮最大执行步数" in result.answer
    assert result.iterations == 3
    assert len(fake.calls) == 2  # 熔断那一轮绝不再请求模型
    assert result.steps[-1]["detail"] == "轮次熔断"


async def test_recursion_limit_is_the_last_resort_fuse():
    """真出现条件边死循环时，GraphRecursionError 也被收敛成友好结果。"""

    script = [tool_result(calls=[tool_call(id=f"c{i}")]) for i in range(12)]
    result = await GraphService(InMemorySaver()).chat(
        deps=_deps(FakeToolCallingLLM(script)),
        thread_id="t-rec",
        message="一直算",
        max_rounds=10,
        recursion_limit=5,
    )
    assert result.error == "recursion_limit"
    assert "执行步数超过上限" in result.answer
    assert result.status == "done"


# ---- interrupt / checkpoint / 身份注入 ---------------------------------------


async def test_interrupt_pauses_and_snapshot_points_at_confirm():
    """申请删除时图停在 confirm，__interrupt__ 变成对外的待审批负载。"""

    fake = FakeToolCallingLLM(
        [tool_result(calls=[tool_call(id="d1", name=DELETE_TOOL_NAME, arguments=_delete_args())])]
    )
    service = GraphService(InMemorySaver())
    result = await service.chat(deps=_deps(fake), thread_id="t-del", message="删掉文档 7")

    assert result.status == "interrupted"
    assert result.interrupt["type"] == "confirm"
    assert result.interrupt["action"]["doc_id"] == 7
    assert "确认删除" in result.answer
    snap = await service.snapshot(deps=_deps(fake), thread_id="t-del")
    assert "confirm" in snap["next"]
    assert snap["pending_action"]["doc_id"] == 7


async def test_resume_approved_across_saver_instances_uses_server_identity(monkeypatch, tmp_path):
    """换 saver 实例（≈ 换进程）仍能从断点恢复；删除身份只认服务端注入。"""

    deleted: list[tuple[int, int]] = []

    async def fake_delete(_db, doc_id: int, owner_id: int) -> bool:
        deleted.append((doc_id, owner_id))
        return True

    monkeypatch.setattr(crud.document, "delete_for_user", fake_delete)
    # 模型参数里塞 user_id=999 / role=admin，模拟提示注入试图越权
    args = _delete_args(7, user_id=999, role="admin")
    fake = FakeToolCallingLLM(
        [tool_result(calls=[tool_call(id="d1", name=DELETE_TOOL_NAME, arguments=args)])]
    )
    db_path = str(tmp_path / "checkpoints.db")

    async with AsyncSqliteSaver.from_conn_string(db_path) as saver1:
        first = await GraphService(saver1).chat(
            deps=_deps(fake), thread_id="t-cross", message="删掉文档 7"
        )
        assert first.status == "interrupted"

    # 另一个 saver 实例打开同一个文件，等价于另一个进程接手这次审批
    async with AsyncSqliteSaver.from_conn_string(db_path) as saver2:
        second = await GraphService(saver2).resume(
            deps=_deps(FakeToolCallingLLM()), thread_id="t-cross", decision="approved"
        )
    assert second.status == "done" and "文档已删除" in second.answer
    assert deleted == [(7, 1)]  # owner_id 来自 ToolContext，不是模型的 999
    assert second.interrupt is None


async def test_resume_denied_never_touches_delete(monkeypatch):
    """拒绝审批时 confirm 节点不执行任何写操作，且补上 tool 回执保证协议完整。"""

    deleted: list[tuple[int, int]] = []

    async def fake_delete(_db, doc_id: int, owner_id: int) -> bool:
        deleted.append((doc_id, owner_id))
        return True

    monkeypatch.setattr(crud.document, "delete_for_user", fake_delete)
    fake = FakeToolCallingLLM(
        [
            tool_result(
                calls=[tool_call(id="d1", name=DELETE_TOOL_NAME, arguments=_delete_args(7))]
            )
        ]
    )
    service = GraphService(InMemorySaver())
    await service.chat(deps=_deps(fake), thread_id="t-deny", message="删掉文档 7")
    result = await service.resume(deps=_deps(fake), thread_id="t-deny", decision="denied")
    assert result.status == "done" and "已取消删除" in result.answer
    assert deleted == []
    assert any(s["node"] == "confirm" for s in result.steps)
