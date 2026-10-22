"""离线索引（RAG 两段式的第一段，第 6 周）：文档 → 切块 → embedding → 向量库。

本周在上传请求内同步执行（学习项目、文档 < 5 万字、本地小模型可接受）；
第 10 周改 BackgroundTasks、第 12 周再换 ARQ 队列，调用方仍是本服务的 ingest_document。

失败语义：ingest 抛异常时调用方回滚整个事务（文档也不留），
所以本周没有 failed 状态残留；status 字段为后台化（W10）先铺好状态机。
"""

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Document, DocumentStatus
from app.services.chunking import chunk_text
from app.services.embedding import get_embedding_client
from app.services.vector_store import get_vector_store


async def ingest_document(db: AsyncSession, doc: Document) -> int:
    """对一个已 flush（有 id）的文档执行切块+向量化+入库。返回写入的 chunk 数。"""
    doc.status = DocumentStatus.PROCESSING
    await db.flush()

    chunks = chunk_text(doc.content)  # 本周 txt/md 直接是纯文本
    embedder = get_embedding_client()
    store = get_vector_store()

    if chunks:
        embeddings = await embedder.aembed_texts(chunks)  # CPU 活在线程池跑
    else:
        embeddings = []

    count = store.upsert_document(
        doc_id=doc.id,
        owner_id=doc.owner_id,
        chunks=chunks,
        embeddings=embeddings,
    )
    doc.status = DocumentStatus.READY
    await db.flush()
    return count


async def delete_document_index(doc_id: int) -> None:
    """删文档时同步清掉它的向量块，避免孤儿向量被检索到。"""
    get_vector_store().delete_document(doc_id)
