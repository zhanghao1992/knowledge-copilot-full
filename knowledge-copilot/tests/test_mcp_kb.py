"""第 9 周 MCP 必修测试：工具发现、属主注入、协议往返（离线，零 LLM 费用）。

覆盖两条路径：FastMCP 内存 Client 直调（不起子进程，验证工具逻辑本身），
以及 stdio 子进程 + langchain-mcp-adapters 转说明书（验证真实协议往返）。
"""

from __future__ import annotations

from fastmcp import Client

from app.services.mcp_kb import (
    build_kb_server,
    call_kb_tool_in_memory,
    load_kb_tool_specs,
)


async def test_in_memory_tool_uses_server_injected_owner():
    """owner_id 由服务端注入：工具签名里没有它，返回值带的是注入值。"""

    text = await call_kb_tool_in_memory("年假", top_k=2, owner_id=7)
    assert "owner=7" in text and "年假" in text
    assert text.count("片段") == 2


async def test_custom_retriever_receives_owner_and_clamped_top_k():
    """替换检索实现后，服务端注入的 owner_id / top_k 原样传给回调。"""

    seen: list[tuple[str, int, int]] = []

    def retriever(query: str, owner_id: int, top_k: int) -> list[str]:
        seen.append((query, owner_id, top_k))
        return ["自定义片段"]

    server = build_kb_server(retriever, owner_id=42)
    async with Client(server) as client:
        result = await client.call_tool(
            "search_knowledge_base", {"query": "报销", "top_k": 3}
        )
    assert "自定义片段" in str(getattr(result, "data", result))
    assert seen == [("报销", 42, 3)]


async def test_stdio_tool_specs_expose_no_owner_parameter():
    """stdio 拉起真实子进程做工具发现；说明书里不能有 owner_id 让模型指定。"""

    specs = await load_kb_tool_specs(owner_id=7)
    fn = next(s["function"] for s in specs if s["function"]["name"] == "search_knowledge_base")
    props = fn["parameters"].get("properties", {})
    assert set(props) == {"query", "top_k"}
    assert "owner_id" not in props
    assert fn["description"]
