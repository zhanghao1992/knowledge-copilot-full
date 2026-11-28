"""第 9 周 MCP 必修：把知识库检索包成标准工具服务，再由 Agent 侧消费。

分层位置：services 层，独立于状态图；graph_agent 只把这里产出的「工具说明书」
拼进给模型的 tools 参数，不直接依赖 MCP 传输细节。

MCP 解决的是「工具怎么被发现和调用」的协议标准化，**不改变安全模型**：
- owner_id 由服务端在启动 stdio 子进程时通过环境变量注入（KC_OWNER_ID），
  工具签名里根本没有它，模型或提示注入都无法指定要查谁的库；
- 独立进程没有 FastAPI 请求的 db session，所以生产接入时要么在 server 内按
  owner_id 自建只读连接，要么把检索换成只读 HTTP 接口；本周用演示语料跑通协议。
- FastMCP 负责 server 端（@tool 装饰器 ≈ W8 的 Pydantic 说明书），
  langchain-mcp-adapters 负责 client 端（把 MCP 工具转成 LangChain/OpenAI 工具描述）。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Protocol

from fastmcp import Client, FastMCP
from langchain_mcp_adapters.client import MultiServerMCPClient

__all__ = ["build_kb_server", "call_kb_tool_in_memory", "load_kb_tool_specs"]


class KbRetriever(Protocol):
    """检索实现的形状：真实接 W7 混合检索时替换这个回调即可。"""

    def __call__(self, query: str, owner_id: int, top_k: int) -> list[str]: ...


def _demo_retriever(query: str, owner_id: int, top_k: int) -> list[str]:
    """离线演示语料：不打向量库、不花 LLM 费用，但能验证协议往返与属主注入。"""

    return [
        f"[演示语料] owner={owner_id}｜关于「{query}」的第 {i + 1} 条片段"
        for i in range(min(top_k, 2))
    ]


def build_kb_server(
    retriever: KbRetriever | None = None, *, owner_id: int | None = None
) -> FastMCP:
    """构造 FastMCP server；owner_id 只从参数或环境变量来，绝不由模型参数提供。

    stdio 子进程由 client 拉起，环境变量是服务端给的（见 load_kb_tool_specs），
    内存测试则直接传 owner_id，避免改全局 os.environ 导致测试互相污染。
    """

    resolved = owner_id if owner_id is not None else int(os.environ.get("KC_OWNER_ID", "0"))
    fn = retriever or _demo_retriever
    server = FastMCP("knowledge-copilot-kb")

    @server.tool
    def search_knowledge_base(query: str, top_k: int = 4) -> str:
        """检索当前账号私有知识库的片段。涉及内部资料、制度、手册时调用。"""

        chunks = fn(query, resolved, max(1, min(top_k, 10)))
        return "\n".join(chunks) if chunks else "未检索到相关资料。"

    return server


async def call_kb_tool_in_memory(query: str, *, top_k: int = 4, owner_id: int = 1) -> str:
    """用 FastMCP 的内存 Client 直调一次，不起子进程（测试与课堂观察用）。

    前端类比：像直接调一个本地函数而不是起 dev server 再发 HTTP；
    验证的是「工具注册 + 参数校验 + 属主注入」这段逻辑本身。
    """

    server = build_kb_server(owner_id=owner_id)
    async with Client(server) as client:
        result = await client.call_tool(
            "search_knowledge_base", {"query": query, "top_k": top_k}
        )
        return str(getattr(result, "data", result))


async def load_kb_tool_specs(
    *, owner_id: int, project_root: str | None = None
) -> list[dict[str, Any]]:
    """通过 stdio 拉起 MCP server，把工具转成 OpenAI 兼容的 tools 说明书。

    坑（0.3.2 实测）：MultiServerMCPClient **不支持** `async with`，
    正确姿势是 `client = MultiServerMCPClient(...); tools = await client.get_tools()`；
    旧教程里的上下文管理器写法会直接抛 NotImplementedError。
    """

    root = project_root or str(Path(__file__).resolve().parents[2])
    client = MultiServerMCPClient(
        {
            "kb": {
                "transport": "stdio",
                "command": sys.executable,
                "args": ["-m", "scripts.week9_mcp_server"],
                # PYTHONPATH 让子进程能 import app.*；KC_OWNER_ID 是服务端注入的身份。
                "env": {"KC_OWNER_ID": str(owner_id), "PYTHONPATH": root},
            }
        }
    )
    tools = await client.get_tools()
    specs: list[dict[str, Any]] = []
    for t in tools:
        schema: dict[str, Any]
        raw = getattr(t, "args_schema", None)
        if isinstance(raw, dict):
            # adapters 0.3.x 直接给 JSON Schema（dict），不是 Pydantic 模型类。
            schema = raw
        elif raw is not None and hasattr(raw, "model_json_schema"):
            schema = raw.model_json_schema()
        else:
            schema = {
                "type": "object",
                "properties": {k: {"type": "string"} for k in (t.args or {})},
            }
        specs.append(
            {
                "type": "function",
                "function": {
                    "name": t.name,
                    "description": t.description or "",
                    "parameters": schema,
                },
            }
        )
    return specs
