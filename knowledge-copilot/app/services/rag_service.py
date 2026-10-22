"""在线问答（RAG 两段式的第二段，第 6 周）：问题 → 检索 → 拼 context → LLM。

抗幻觉三件套（本周先记住，第 7 周深化）：
1. 低温度（0.1）减少自由发挥；
2. 明确指令「只依据片段，信息不足就说无法回答」；
3. 要求引用来源编号，答案可核对。
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Document, User
from app.services.embedding import get_embedding_client
from app.services.llm import LLMClient, get_llm_client
from app.services.vector_store import ChunkHit, get_vector_store

TOP_K = 4

RAG_SYSTEM = """你是知识库问答助手。只能根据下面提供的【参考片段】回答用户问题。
规则：
1. 答案必须能在片段中找到依据；片段信息不足时，直接回答"根据现有资料无法回答"，不要编造。
2. 回答末尾用 [1][2] 标注引用了哪些片段。
参考片段：
{context}"""


async def answer_question(
    db: AsyncSession,
    user: User,
    question: str,
    *,
    llm: LLMClient | None = None,
) -> dict:
    """检索当前用户文档里最相关的 top-k 片段，交给 LLM 基于片段回答。"""
    embedder = get_embedding_client()
    store = get_vector_store()
    llm = llm or get_llm_client()

    q_embedding = await embedder.aembed_query(question)
    # owner 隔离在向量检索层强制执行：只能命中自己的 chunk
    hits = store.search(query_embedding=q_embedding, owner_id=user.id, top_k=TOP_K)

    # 拿命中片段所属文档的标题（引用溯源；第 7 周细化）
    sources = await _build_sources(db, hits)

    context = "\n\n".join(f"[{i + 1}] {h.text}" for i, h in enumerate(hits))
    if not context:
        # 一篇 ready 文档都没有/没有任何 chunk：不发给模型，直接拒答更诚实
        return {
            "answer": "根据现有资料无法回答",
            "sources": [],
            "hit_count": 0,
        }

    resp = await llm.chat(
        [
            {"role": "system", "content": RAG_SYSTEM.format(context=context)},
            {"role": "user", "content": question},
        ],
        temperature=0.1,  # RAG 要低温、要忠实
    )
    return {
        "answer": resp.content,
        "sources": sources,
        "hit_count": len(hits),
    }


async def _build_sources(db: AsyncSession, hits: list[ChunkHit]) -> list[dict]:
    """把向量命中翻译成可给前端/用户看的来源信息。"""
    if not hits:
        return []
    doc_ids = {h.doc_id for h in hits}
    rows = (
        await db.execute(select(Document).where(Document.id.in_(doc_ids)))
    ).scalars().all()
    titles = {d.id: d.title for d in rows}
    return [
        {
            "index": i + 1,
            "doc_id": h.doc_id,
            "title": titles.get(h.doc_id, f"文档 {h.doc_id}"),
            "chunk_idx": h.chunk_idx,
            "snippet": h.text[:120],
            "distance": round(h.distance, 4),
        }
        for i, h in enumerate(hits)
    ]
