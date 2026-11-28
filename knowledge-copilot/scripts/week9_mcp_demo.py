"""第 9 周 MCP 演示：一次内存调用 + 一次真实 stdio 子进程往返（离线、零费用）。

运行：cd knowledge-copilot && uv run python -m scripts.week9_mcp_demo
用途：验证「FastMCP 暴露工具 → adapters 发现工具 → 转成 LLM 说明书」这条链路，
以及 owner_id 由服务端注入而非模型参数提供。结果记进 WEEK9-NOTES.md。
"""

import asyncio

from app.services.mcp_kb import call_kb_tool_in_memory, load_kb_tool_specs


async def main() -> None:
    """依次跑内存直调和 stdio 往返，打印可观察结果。"""

    print("=== 1) 内存 Client 直调（不起子进程） ===")
    text = await call_kb_tool_in_memory("年假怎么算", top_k=2, owner_id=7)
    print(text)

    print("\n=== 2) stdio 子进程 + adapters 转成工具说明书 ===")
    specs = await load_kb_tool_specs(owner_id=7)
    for spec in specs:
        fn = spec["function"]
        print(f"工具名: {fn['name']}")
        print(f"  说明: {fn['description'][:60]}")
        print(f"  参数: {list(fn['parameters'].get('properties', {}))}")
        print(f"  含 owner_id 参数: {'owner_id' in fn['parameters'].get('properties', {})}")


if __name__ == "__main__":
    asyncio.run(main())
