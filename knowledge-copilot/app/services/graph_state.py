"""第 9 周 LangGraph 的 State 定义：整张图里流动的数据长什么样。

分层位置：services 层，被 graph_agent.py 的各个节点读写；routes 层不直接碰 state，
只拿 run_graph 返回的摘要。前端类比：State ≈ Redux 的 store，reducer ≈ 合并规则。

为什么先写这个文件：节点和边都围绕 state 转，state 没想清楚就画图必然返工
（课程坑 1）。三个关键设计：

1. `messages` 必须用 `add_messages` 追加 reducer。LangGraph 普通字段默认「后来者覆盖」，
   若用它存对话，agent 节点写一次就会把用户消息、工具回执全冲掉。
2. **db session / LLM 客户端绝不进 state**。checkpoint 会在每个节点边界把整个 state
   序列化存盘：连接对象不可序列化，而且会把快照撑爆。它们由闭包（GraphDeps）持有，
   这也是 resume 能换一个请求、换一个 db session 继续跑的前提。
3. `steps` 用 `operator.add` 做自定义 reducer，演示「哪些字段适合追加、哪些适合覆盖」：
   过程日志只增，context / pending_action / error 则应该被最新一次结果覆盖。
"""

from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict

from langgraph.graph.message import add_messages

__all__ = ["AgentState", "initial_state"]


class AgentState(TypedDict):
    """一次图执行中的全部可持久化数据；字段都必须是可序列化的普通值。"""

    # 对话消息：LangChain 的 BaseMessage 列表，add_messages 保证追加而非覆盖。
    messages: Annotated[list[Any], add_messages]
    # 身份由服务端在入口写入，模型参数里没有 user_id；进 checkpoint 也安全（只是个 int）。
    user_id: int
    # 检索节点预取的片段，只留文本不留整篇文档，避免快照膨胀（课程坑 7）。
    context: list[str]
    # 过程记录：每个节点追加自己的一步，前端据此画图执行时间线。
    steps: Annotated[list[dict[str, Any]], operator.add]
    # 待人工审批的危险动作；confirm 节点消费完会显式清空。
    pending_action: dict[str, Any] | None
    # 模型/节点失败时写这里，让图走 END 并返回可解释的文案，而不是抛 500。
    error: str | None
    # 已经跑过几轮 agent 节点，用于友好熔断。
    iterations: int


def initial_state(message: str, user_id: int) -> dict[str, Any]:
    """构造一次新对话的图输入；未给的字段由各节点按需补齐。

    只传 user 消息：system 由 agent 节点按当轮 context 动态拼，不放进持久化历史，
    否则每轮 checkpoint 都重复存一份长 prompt（也方便以后单独改 system）。
    """

    return {
        "messages": [{"role": "user", "content": message}],
        "user_id": user_id,
        "context": [],
        "steps": [],
        "pending_action": None,
        "error": None,
        "iterations": 0,
    }
