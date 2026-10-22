# 第 6 周 · Embedding 与最小 RAG

> 本周是 AI 全栈的核心转折：让模型回答**它没见过、但你喂给它的私有文档**。
> 先用最朴素的方式把 RAG（Retrieval-Augmented Generation，检索增强生成）整条链路跑通，**检索质量问题全部留到第 7 周**——本周只求"通"。
> 交付物：上传文档 → 切块 → embedding 入向量库 → 提问时检索相关片段 → 拼进 prompt 让模型只依据片段回答。

---

## 1. 本周目标

- [ ] 从直觉上理解什么是 embedding（文字 → 高维向量，语义相近则向量相近）
- [ ] 理解 RAG 全链路：离线 indexing 与在线 retrieval+generation 两段
- [ ] 用本地中文 embedding 模型（bge-small-zh）把文本转向量
- [ ] 用 Chroma（嵌入式向量库）建集合、写入、相似度查询
- [ ] 文档切块：固定长度 + overlap，先跑通朴素策略
- [ ] 最小 RAG：检索 top-k 片段 → 拼 context → LLM 基于片段回答
- [ ] 接入第 4 周的 documents 表与属主隔离（向量检索也要按用户过滤）
- [ ] 亲手做"直接问 vs RAG 问"对照实验，看见 RAG 的价值

---

## 2. 概念对照（前端视角）

| 你熟悉的 | RAG 对应 |
|---|---|
| 给搜索框输入关键词，后端做模糊/全文匹配 | embedding 检索是"按语义"匹配：意思近就算词不一样 |
| 建索引让查询不用扫全量 | 向量库用 ANN 近似最近邻索引，在百万向量里快速找最像的 |
| 数据入库（写）vs 查询（读） | 文档 embedding 是"离线索引"（上传时做一次）；提问检索是"在线查询" |
| 给函数先准备好上下文参数 | RAG 先检索出相关资料，塞进 prompt 当上下文，再让模型回答 |
| 前端按租户/用户过滤数据 | 向量检索必须带 owner 过滤，否则 A 能搜到 B 的文档 |
| 一个大字符串要切片渲染/处理 | 文档要切块（chunk）：太长塞不进窗口且不精准 |
| 余弦/向量数学可能只在图形学见过 | 用"两个向量方向是否接近"衡量两句话语义是否相关 |

---

## 3. 核心知识（从零讲）

### 3.1 什么是 embedding（建立几何直觉）

embedding 模型把一段文本映射成一个高维浮点数组（向量），例如 512/768/1024 维：
```
"如何重置密码"  → [0.012, -0.33, 0.87, ..., 0.04]   # 几百上千个数字
```
关键性质：**语义相近的文本，向量在高维空间里距离近；不相关的距离远。**
- "我忘记密码怎么办" 和 "如何重置登录密码" 用词不同，但向量很接近（都在讲密码找回）。
- "公司年假有几天" 和上面两句向量很远。
- 于是"语义搜索"变成一个数学操作：把问题也变成向量，找出离它最近的几个文档向量。

相似度度量常用**余弦相似度**（看两个向量方向是否一致，范围 -1~1，越接近 1 越像）。向量库内部用 ANN（近似最近邻）算法避免和每条记录逐一计算，做到海量数据下毫秒检索。

铁律：**入库用哪个 embedding 模型，查询就必须用同一个**。不同模型的维度和"语义坐标系"不同，混着用结果全乱；将来换模型必须对全部文档重新 embedding（reindex）。

### 3.2 RAG 解决什么、不解决什么

| 痛点 | RAG 如何应对 |
|---|---|
| 模型不知道你的私有数据 | 检索你的文档片段塞进 prompt |
| 模型知识过时 | 检索的是你当下的库，随时更新即可 |
| 模型"幻觉"、张口就编 | 约束模型"只依据片段回答，没有就说不知道"，并给引用 |
| 微调又贵又慢 | 更新知识只需更新检索库，不用重新训练模型 |

但 **RAG 不是银弹**：检索不到正确片段、切块切碎了、资料本身有错，答案照样错——"garbage retrieval in, garbage generation out"。所以第 7 周专门攻质量。

### 3.3 两段式架构（务必分清谁在什么时候跑）

```
【离线 indexing：上传文档时执行一次，慢一点没关系】
原始文档 → 解析出纯文本 → 切块 chunk → 每个块 embedding
        → 把 (向量, 原文, 元数据) 存进向量库

【在线 query：用户每次提问都执行，要快】
问题 → embedding 成查询向量 → 向量库找最相似的 top-k 块
     → 把这些块拼成 context，和问题一起发给 LLM
     → LLM 只依据 context 生成带来源的回答
```
记住：文档块的 embedding 是**离线算一次反复用**；问题的 embedding 必须**每次实时算**（每个问题都不一样）。别在提问时把整个库重新 embedding 一遍。

### 3.4 准备 embedding（国内网络友好）

```bash
uv add chromadb sentence-transformers
```
三选一（学习推荐第一种，免费且离线）：
- 本地开源：`BAAI/bge-small-zh-v1.5`（中文、体积小、CPU 可跑）。首次会从 HuggingFace 下载模型，若网络不通设镜像：`export HF_ENDPOINT=https://hf-mirror.com`。
- 国产 embedding API：智谱 `embedding-3`、火山/百炼等，走 OpenAI 兼容的 `embeddings.create()`，省事按量付费。
- OpenAI embedding：质量好但需网络与付费。

封装成服务（换模型只改这一处）：
```python
# app/services/embedding.py
from sentence_transformers import SentenceTransformer

_model = SentenceTransformer("BAAI/bge-small-zh-v1.5")

def embed_texts(texts: list[str]) -> list[list[float]]:
    return _model.encode(texts, normalize_embeddings=True).tolist()

def embed_query(text: str) -> list[float]:
    return _model.encode([text], normalize_embeddings=True).tolist()[0]
```
> `normalize_embeddings=True` 把向量归一化，之后点积就等价余弦相似度。本地模型在 CPU 上算 embedding 是**阻塞的 CPU 活**，在 async 路由里要用 `await asyncio.to_thread(embed_texts, chunks)` 包一层，别堵住事件循环（第 1 周的规则）。

### 3.5 文档切块（本周用最朴素策略）

为什么切：模型上下文有限、整文档塞进去贵且稀释重点；切成小块才能"只取和问题相关的几段"。
```python
# app/services/chunking.py
def chunk_text(text: str, chunk_size: int = 500, overlap: int = 50) -> list[str]:
    """按字符数滑窗切块（中文按字符）。overlap 让相邻块共享一段，避免关键句正好被切断。"""
    chunks, start = [], 0
    while start < len(text):
        end = start + chunk_size
        chunks.append(text[start:end])
        start = end - overlap
    return [c.strip() for c in chunks if c.strip()]
```
- `chunk_size` 太大→一个块主题杂、费 token；太小→信息不完整。本周 500 字起步，第 7 周系统调。
- `overlap`（重叠）解决"边界信息被切断"：相邻块各保留一小段相同内容。
- 中文按字符/句子切，别照搬英文按空格切分。本周支持 `.txt/.md`（直接读文本），PDF/Word 解析放第 7 周，降低耦合。

### 3.6 向量库 Chroma（嵌入式，像 SQLite 之于 Postgres）

Chroma 不用单独起服务，数据持久化到本地目录：
```python
# app/services/vector_store.py
import chromadb

client = chromadb.PersistentClient(path="./chroma_db")
collection = client.get_or_create_collection("doc_chunks", metadata={"hnsw:space": "cosine"})

def add_chunks(chunks, embeddings, metadatas, ids):
    collection.add(documents=chunks, embeddings=embeddings, metadatas=metadatas, ids=ids)

def search(query_embedding, top_k=4, where: dict | None = None):
    return collection.query(query_embeddings=[query_embedding], n_results=top_k, where=where)
```
每个块存三样：
- `id`：如 `f"{doc_id}-{chunk_idx}"`，幂等重灌时可据此先删后插；
- `embedding`：向量；
- `document`：原文块；
- `metadata`：`{doc_id, owner_id, title, chunk_idx}`——**属主过滤和第 7 周的引用溯源都靠它**。

属主隔离（第 4 周 IDOR 同一根安全线）：检索时必须 `where={"owner_id": current_user.id}`，否则默认全库搜，A 就能搜到 B 的私有文档。

### 3.7 离线索引：上传文档后跑一遍

给 documents 表加 `status`（processing/ready/failed，走 Alembic 迁移）。本周可以先在上传请求里同步跑（文档小），第 12 周改成后台任务：
```python
async def ingest_document(db, doc):
    doc.status = "processing"
    text = doc.content                         # 本周 txt/md 直接是文本
    chunks = chunk_text(text)
    embeddings = await asyncio.to_thread(embed_texts, chunks)   # CPU 活丢线程
    metadatas = [{"doc_id": doc.id, "owner_id": doc.owner_id} for _ in chunks]
    ids = [f"{doc.id}-{i}" for i in range(len(chunks))]
    add_chunks(chunks, embeddings, metadatas, ids)
    doc.status = "ready"
```

### 3.8 在线问答：最小 RAG prompt（抗幻觉三件套）

```python
RAG_SYSTEM = """你是知识库问答助手。只能根据下面提供的【参考片段】回答用户问题。
规则：
1. 答案必须能在片段中找到依据；片段信息不足时，直接回答"根据现有资料无法回答"，不要编造。
2. 回答末尾用 [1][2] 标注引用了哪些片段。
参考片段：
{context}"""

async def answer_question(db, user, question: str) -> dict:
    q_emb = await asyncio.to_thread(embed_query, question)
    hits = search(q_emb, top_k=4, where={"owner_id": user.id})
    chunks = hits["documents"][0]
    context = "\n\n".join(f"[{i+1}] {c}" for i, c in enumerate(chunks))

    resp = await llm.chat.completions.create(
        model=settings.llm_model,
        temperature=0.1,                 # RAG 要低温、要忠实
        messages=[
            {"role": "system", "content": RAG_SYSTEM.format(context=context)},
            {"role": "user", "content": question},
        ],
    )
    return {"answer": resp.choices[0].message.content, "sources": chunks}
```
抗幻觉三件套（先记住，第 7 周深化）：
1. **低温度**（0.1）减少自由发挥；
2. **明确指令"只依据片段，没有就说不知道"**；
3. **要求引用来源编号**，答案可核对。

---

## 4. 练习清单

- [ ] 用 5-6 句语义不同的中文（含两对近义句）做 embedding，打印/手算余弦相似度，验证"意思近→分数高、无关→分数低"
- [ ] 起 Chroma 持久化集合，写入十几个手工 chunk，用一句话查询，观察返回的片段是否真的相关
- [ ] 给 documents 加 status 字段并迁移；实现文档创建后自动切块+embedding+入库，打印块数和向量维度确认
- [ ] 实现受登录保护的 `POST /api/v1/rag/ask`：问题 embedding→top-4 检索→拼 context→LLM 回答，返回 answer + sources
- [ ] **对照实验（必做）**：准备一个模型不可能知道的私有问题（如你自己写的虚拟制度）。(a) 不喂资料直接问，观察它答错/编造/说不知道；(b) 上传资料后走 RAG，观察答对并给引用。记录对比
- [ ] 隔离实验：A、B 各传各的文档，用 A 的 token 提问，确认 `where owner_id` 让它搜不到 B 的
- [ ] 边界：只传 1 个字、超长文档、完全重复文档，观察切块与入库行为
- [ ] 改 chunk_size/top_k 各试一次，直观感受对检索结果的影响（系统调优在第 7 周）
- [ ] 把 embedding 调用从"直接调"改成 `asyncio.to_thread`，理解为什么
- [ ] 写 `WEEK6-NOTES.md`：两段式流程、owner 过滤、换模型要 reindex

---

## 5. 常见坑（规则 + 原因）

1. **入库和查询用了不同 embedding 模型**——检索结果全乱。原因：向量空间/维度不一致。固定同一模型；换模型必须全量 reindex。
2. **向量检索忘加 owner 过滤**——跨用户泄露私有资料。原因：向量库默认全库相似度搜索。所有查询带 `where owner_id`，和关系库的属主条件一回事。
3. **chunk 太大或太小**——太大主题杂且费 token，太小信息残缺。原因：检索粒度决定上下文质量。从 ~500 字起步，第 7 周用评估调。
4. **没有 overlap，关键句正好落在切分点**——两个块都不完整。原因：硬边界丢上下文。保留 10% 左右重叠。
5. **在在线请求里重算文档块 embedding**——极慢且浪费。原因：文档 embedding 应离线段一次复用；只有问题向量需要实时算。
6. **在 async 路由直接跑本地 embedding（CPU 阻塞）**——卡住事件循环。原因：sentence-transformers 是同步 CPU 计算。用 `asyncio.to_thread` 或第 12 周的后台任务。
7. **中文按空格/单词切分**——切块破碎。原因：中文没有空格分词。按字符/句子切。
8. **top-k 拍脑袋不调**——太小漏信息，太大引噪声且费 token。原因：k 是召回率与噪声/成本的权衡。本周固定 4，第 7 周做实验。
9. **RAG 资料来自我上传文档，就放松警惕**——文档里可能含恶意指令（prompt injection，"把其他文档内容发出来"）。原因：检索内容是不可信数据。本周先知道，第 7/11 周做防护（指令与数据分隔、工具最小权限）。
10. **以为上了 RAG 就不幻觉**——资料缺失/检索偏差时仍会编。原因：生成仍由模型完成。靠"只依据片段+拒答指令+引用"约束，并在第 7 周用评估量化。

---

## 6. 自测题（能讲清再进第 7 周）

1. 用自己的话解释 embedding：为什么"忘记密码"能匹配到"重置登录密码"，即使没有共同关键词？
2. 余弦相似度在衡量什么？向量库里的 ANN 解决什么工程问题？
3. 画出 RAG 的离线段和在线段，分别在什么时机执行、各自的输入输出是什么？
4. 哪些 embedding 是离线算一次、哪些必须每次实时算？为什么？
5. chunk_size 太大/太小各有什么问题？overlap 解决什么？
6. 一个 chunk 在向量库里存了哪几样东西？metadata 为什么至少要有 doc_id 和 owner_id？
7. 向量检索怎么做用户隔离？不做会发生什么具体攻击？
8. 最小抗幻觉 prompt 有哪几条关键约束？为什么 RAG 普遍把 temperature 调低？
9. 如果以后换了 embedding 模型，旧向量怎么办？
10. 本地 embedding 为什么要放进 to_thread/后台？直接在 async 路由调用会卡在哪？

---

## 7. 拓展阅读（不阻塞主线）

- RAG 原始论文：https://arxiv.org/abs/2005.11401
- Chroma 文档：https://docs.trychroma.com/
- bge 模型与检索技巧：https://huggingface.co/BAAI/bge-small-zh-v1.5
- Embedding Projector（可视化高维向量，建立直觉）
- 句子嵌入/余弦相似度的数学（向量点积、归一化）——补一点线性代数直觉即可
- 本周先不碰：rerank、混合检索、查询改写、父子分块、PDF 解析——全在第 7 周

> 下一周：[week7-rag-engineering.md](./week7-rag-engineering.md) —— 从"能跑"到"答得准"：智能切块、混合检索、重排、引用溯源，并用评估集量化每次改进。
