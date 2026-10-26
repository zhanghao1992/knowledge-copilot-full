"""services 层：业务规则，不 import FastAPI（不认识 Request/Response）。

本周数据存在进程内存里，重启即丢——这正是第 3 周要引入数据库的原因。
真实项目这一层会换成 repository + 数据库，但路由（HTTP 层）不用改，
这就是 week2 文档里「分层」的价值。

——以上为第 2 周时的说明，作为学习演进的锚点保留。当前（week5-7）本层已发展为：
llm/chat_service（对话）、doc_loader/chunking/embedding/ingest_service（离线索引）、
vector_store/keyword_index/retrieval/rerank/query_rewrite/context_budget/rag_service
（在线检索增强生成）。数据流总览见各模块顶部 docstring：
离线 读文件 → 父子切块 → 向量化 → 双写向量库/BM25；
在线 改写 → 双塔召回 → RRF 融合 → 门控/精排 → 预算裁剪 → LLM 生成。
"""
