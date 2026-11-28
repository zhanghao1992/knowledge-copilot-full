"""MCP stdio 服务入口：由 langchain-mcp-adapters 以子进程方式拉起。

分层位置：scripts（可独立运行的实验/运维脚本），只做「组装并启动」：
server 的定义在 app/services/mcp_kb.py，避免业务实现散落到脚本里。

坑：stdio 传输把 stdout 占作协议通道，这里绝不能 print 调试信息，
否则会污染 JSON-RPC 帧，client 端直接解析失败。日志要写 stderr。
"""

from app.services.mcp_kb import build_kb_server

if __name__ == "__main__":
    # owner_id 来自环境变量 KC_OWNER_ID（由 client 启动时注入），模型无法指定。
    build_kb_server().run(transport="stdio")
