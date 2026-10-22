# 第 6 周笔记：Embedding + 最小 RAG（bge-small-zh × Chroma）

> 主线：把"只能聊天的模型"升级成"读过我们私有文档的模型"。两段式流程——
> **离线**把文档切块、向量化、存进向量库（ingest）；**在线**把问题向量化、
> 检索最像的块、塞进 prompt 让模型照着答（retrieval-augmented generation）。
> 模型权重/向量库全部可替换：embedding 与向量库都依赖 Protocol，测试用假实现。

## 本周交付

- `POST /api/v1/rag/ask`：登录用户对**自己的**文档提问，返回 `answer` + `sources`（含
  doc_id/title/chunk_idx/snippet/distance）+ `hit_count`。
- 文档状态机 `documents.status`：`processing / ready / failed`，Alembic 迁移
  `0165ad5326c1`（batch 模式，SQLite/Postgres 双验证；显式 CHECK 约束）。
- 五个服务：`services/chunking.py`（切块）、`services/embedding.py`（bge 向量化）、
  `services/vector_store.py`（Chroma + 内存实现）、`services/ingest_service.py`（离线段）、
  `services/rag_service.py`（在线段）。
- 上传/PATCH 文档后同步重灌索引（幂等：先按 doc_id 删旧块再写新块）；DELETE 文档先清向量。
- 实验脚本：`scripts/week6_embedding_demo.py`（句向量几何直觉）、
  `scripts/week6_rag_experiment.py`（裸 LLM vs RAG + 跨租户隔离，真实链路）。
- `app/models.py` 单文件拆成 `app/models/` 包（base/enums/user/document/chat + `__init__`
  再导出，`from app.models import X` 的全项目引用零改动）。
- 测试 71 全绿（新增 test_chunking 5 / test_rag 8 / test_document_status 3），ruff 干净。

## 核心概念（自测题口径）

1. **为什么需要 embedding**：LLM 不懂"意思相近"，只懂 token；embedding 把文本映射成
   固定维向量（bge-small-zh 是 **512 维**），语义近的文本向量夹角小。余弦相似度
   `cos(a,b)=a·b/(|a||b|)` ∈ [-1,1]，向量归一化后就是点积。
   实测（demo 脚本）：「忘记密码」vs「重置密码」**0.74**、「年假几天」vs「休假天数规定」
   **0.64**；无关对只有 0.22–0.29。query「账号密码找回流程」最近邻正是两句密码相关句
   （0.70/0.68），第三名骤降到 0.38——**关键词完全不同也能被召回，这就是语义检索**。
2. **RAG 两段式**：离线 ingest（切块→embedding→入库）与在线 ask（问题 embedding→
   top_k 检索→拼 context→LLM）。检索和生成解耦，文档更新只需重灌，不用重训模型。
3. **chunking 是工程权衡**：块太大→召回不精准、稀释 prompt；太小→丢上下文。本周
   500 字/块、相邻 50 字重叠（滑窗 step=450），重叠防止句子被边界切断。中文按字符切，
   不按空格。
4. **属主隔离在检索层强制**：向量检索的 `where={"owner_id": ...}` 是**必填参数**
   （Protocol 签名上就强制），不是"查完再过滤"——查完再过滤等于先泄漏。测试用两个用户
   实证：B 的库里没资料时 `hit_count=0`，直接走"无法回答"分支，模型都不调用。
5. **抗幻觉 prompt 三件套**：①只能根据【参考片段】回答；②信息不足就说"根据现有资料
   无法回答"；③引用编号 [1][2] 与 sources 对齐。命中 0 块时**根本不调模型**直接拒答，
   省钱且杜绝硬编。
6. **sources 可溯源**：每个来源带 chunk_idx 和 distance，回答能点回原文。distance 是
   **余弦距离 = 1 - 相似度，越小越像**（不是相似度本身，看数字方向别反了）。
7. **低温 RAG**：检索增强问答 temperature=0.1，要的是忠实复述而非发挥。

## 对照实验结果（真实 DeepSeek + 真实 bge + Chroma）

一篇编造的《秘银员工手册》（12 天年假/双签报销/M4 MBP）：

| 问题 | 裸 LLM | RAG |
|---|---|---|
| 入职发什么电脑 | 明确拒答"内部信息查不到" | 精确答出 14" MBP / M4 / 24GB |
| 年假几天 | 答国家《条例》通用 5/10/15 天（**对这家公司是错的**） | 答公司特有 12 天 + 3/31 顺延作废 |
| 报销谁签字 | 给通用"经办人→部门→财务"流程 | 答直属上级+财务双签、5000 元总监预审批 |

最有教学价值的是年假那题：裸模型答得头头是道、引用了真实法规，但公司私有制度和国家
通用规则**不一样**——RAG 的价值不是"模型不会答"，而是"让模型在通用知识之外，
优先依据我们喂的私有事实回答"。跨用户 B 检索命中 0 且拒答、空问题 422，边界成立。

## 本周踩到的坑

### 坑 1：沙箱里 HuggingFace 默认缓存目录不可写
`~/.cache/huggingface` 在当前沙箱 `PermissionError: Operation not permitted`。
解法：模型缓存放项目内，跑任何加载模型的命令都带上
`HF_HOME="$PWD/.hf-cache" HF_ENDPOINT=https://hf-mirror.com`（后者是国内镜像，
不挂镜像下 modelscope/sentence-transformers 权重会超时）。`.hf-cache/` 已进 .gitignore。

### 坑 2：`Enum(native_enum=False)` 在 SQLite 上不生成 CHECK
SQLAlchemy 2 的 non-native Enum 在 Postgres 上建 VARCHAR + CHECK，但在 SQLite 上
**只给 VARCHAR，没有约束**——`test_database_check_rejects_illegal_status` 一开始
"DID NOT RAISE"。解法：模型里手写 `CheckConstraint("status IN (...)",
name="ck_documents_status")`，迁移里也显式建，两边都写死，数据库层兜底不依赖方言行为。

### 坑 3：SQLite 迁移不能在线加约束 → batch_alter_table
`op.create_check_constraint` 在 SQLite 报
`NotImplementedError: No support for ALTER of constraints in SQLite dialect`。
必须 `with op.batch_alter_table('documents') as batch_op:`（copy-and-move）；
在 Postgres 上 batch 会自动退化成普通 ADD COLUMN / ADD CONSTRAINT，一份迁移两库通吃。

### 坑 4：路由里直接调 `get_llm_client()` 会让依赖覆盖失效
初版 `rag.py` 在函数体里 `llm = get_llm_client()`，测试的 dependency_overrides
完全不生效，FakeLLM 被绕过、`last_temperature` 永远 None。规则：**任何要在测试里被
替换的依赖，必须出现在路由签名里 `= Depends(...)`**。embedding/vector store 是
模块级 override（不走 FastAPI DI），两者模式不同，别混。

### 坑 5：测试造的"长文档"恰好 500 字只切出 1 块
25 字 × 20 = 正好 500，`hit_count==4` 的断言失败。滑窗第一块就是 [0,500)，全文只够
一块。改成 ×60=1500 字后按 500/50 切 4 块。边界值（恰好等于 chunk_size）要专门留心。

### 坑 6：同步 CPU 推理不能堵住事件循环
`model.encode()` 是同步重 CPU 调用，直接放在 async 函数里会卡住整个 event loop。
`aembed_texts` 用 `await asyncio.to_thread(self.embed_texts, texts)` 丢到线程池；
模型本身用惰性初始化（首次调用才 import sentence_transformers / torch），
保证 `import app.main` 和纯单元测试不付 torch 加载代价。

## 工程备注 / 留给后面的债

- **换 embedding 模型必须全量 reindex**：向量空间不同，新旧向量不能共存检索。
  W11 迁 pgvector 或升级 bge-m3/Qwen3-Embedding 时要重建整个 collection——
  这也是 W7 要先攒 eval 集的原因（迁移后跑回归，质量退化能被发现）。
- 本周 ingest 在请求事务内**同步**执行，上传大文档会慢且一直 processing；
  W10 改 FastAPI BackgroundTasks 跑通真异步闭环（状态才有意义），W12 上 ARQ。
  目前失败靠事务回滚，不留 failed 残行。
- Chroma 持久化在 `./chroma_db`（已 gitignore），与 Postgres 是两套独立存储，
  删文档要两边都删，没有跨库事务——DELETE 路由里先清向量再删关系行。
- `include_usage`、流式悬挂消息等 W5 遗留按评审结论排在 W10 与前端联调一起处理。

## 下周（W7）预告

RAG 工程化：BM25 关键词检索（**rank-bm25 / `rank_bm25.BM25Okapi`**，不是评审中
被打假的 rank-bm24）+ 向量检索混合、RRF 融合、rerank、攒 eval 问答集
（精确率/召回率/命中@k）驱动迭代，而不是凭感觉调参。
