"""RAG 在线问答接口（第 6 周建，第 7 周升级混合检索）。

  POST /api/v1/rag/ask   基于「我的文档」回答：
      问题 embedding → 向量召回 + BM25 召回 → RRF 融合 →（可选）重排 → LLM

属主隔离在两路检索层各自强制执行（where owner_id），跨用户文档搜不到。
"""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app import schemas
from app.api.deps import get_current_user, get_db
from app.models import User
from app.services.llm import LLMClient, get_llm_client
from app.services.rag_service import answer_question
from app.services.rerank import Reranker, get_reranker

router = APIRouter(prefix="/rag", tags=["rag"])


@router.post("/ask", response_model=schemas.RagAnswerOut)
async def ask(
    body: schemas.RagAskIn,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
    # 必须走 Depends：测试才能用 dependency_overrides 注入 FakeLLMClient / FakeReranker
    llm: LLMClient = Depends(get_llm_client),
    reranker: Reranker | None = Depends(get_reranker),
) -> dict:
    """POST /api/v1/rag/ask：用「我的文档」检索增强后回答，需登录（401）。

    路由本身很薄：鉴权 + 解析问题/历史后，整条检索-重排-生成链路交给
    rag_service.answer_question。reranker 可选（默认关闭，未启用时为 None）。
    请求体里的 history 是前端带来的多轮上下文；检索与生成的属主隔离在服务/检索层强制。
    """
    result = await answer_question(
        db,
        current_user,
        body.question,
        history=[m.model_dump() for m in body.history],
        llm=llm,
        reranker=reranker,
    )
    return result
