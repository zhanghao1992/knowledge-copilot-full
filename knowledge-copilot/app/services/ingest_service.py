"""离线索引（RAG 两段式的第一段）：文档 → 结构化切块 → embedding → 向量库 + BM25。

第 7 周升级：
- 切块从 W6 朴素字符滑窗换成 structure_text：按 Markdown 标题切节，产出
  「子块（精准检索）+ 父块整节（喂 LLM）」和齐全的溯源元数据；
- 双写：子块文本同时进向量库与 BM25 关键词索引（混合检索的两路召回），
  父块只进 BM25 语料（向量库 metadata 不收长文本）。
- 两个存储都不参与关系库事务，失败语义仍沿用 W6：ingest 抛异常则调用方
  回滚关系行，向量/索引侧的幂等重灌保证重试不会残留翻倍。

本周仍在上传请求内同步执行；第 10 周改 BackgroundTasks、第 12 周换 ARQ，
调用方依旧是本服务的 ingest_document。
"""

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Document, DocumentStatus
from app.services.chunking import structure_text
from app.services.embedding import get_embedding_client
from app.services.keyword_index import get_keyword_index
from app.services.vector_store import get_vector_store


async def ingest_document(db: AsyncSession, doc: Document) -> int:
    """对一个已 flush（有 id）的文档执行结构化切块 + 双写索引。返回子块数。

    参数：db 为请求级异步会话；doc 必须已 flush（拿到主键 id），因为
    向量库与 BM25 都用 doc_id 关联关系库行。异常会向上抛，由调用方
    回滚关系库状态；两侧存储的 upsert 都是「先删后插」幂等的，可安全重试。
    """
    # 先置 PROCESSING 并 flush：前端列表能看到「处理中」，也为先落状态再干活
    doc.status = DocumentStatus.PROCESSING
    await db.flush()

    # RAG 离线段流水线（可类比前端 compose：每阶段的输出喂给下一阶段）：
    # 原文 -> structure_text(父子切块) -> aembed_texts(向量化) -> 双写两个索引
    chunks = structure_text(doc.content)
    texts = [c.text for c in chunks]
    embedder = get_embedding_client()
    store = get_vector_store()
    keyword = get_keyword_index()

    # 空文档不调模型（LocalBGE 对空列表也短路，这里省一次事件循环调度）
    embeddings = await embedder.aembed_texts(texts) if texts else []

    # 溯源元数据：向量库存标量（section_path 序列化为分隔字符串）
    vector_metas = [
        {
            "chunk_idx": c.chunk_idx,
            "section": c.section,
            "section_path": c.section_path,
            "char_start": c.char_start,
        }
        for c in chunks
    ]
    # BM25 语料额外持有父块整节原文，供命中后查表喂 LLM
    keyword_metas = [
        {
            "chunk_idx": c.chunk_idx,
            "section": c.section,
            "parent_text": c.parent_text,
        }
        for c in chunks
    ]

    store.upsert_document(
        doc_id=doc.id,
        owner_id=doc.owner_id,
        chunks=texts,
        embeddings=embeddings,
        metadatas=vector_metas,
    )
    keyword.upsert_document(
        doc_id=doc.id,
        owner_id=doc.owner_id,
        chunks=texts,
        metadatas=keyword_metas,
    )

    doc.status = DocumentStatus.READY
    await db.flush()
    return len(chunks)


async def delete_document_index(doc_id: int) -> None:
    """删文档时同步清掉两边的子块，避免孤儿数据被检索到。"""
    get_vector_store().delete_document(doc_id)
    get_keyword_index().delete_document(doc_id)
