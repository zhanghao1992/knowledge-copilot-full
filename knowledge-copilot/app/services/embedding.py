"""Embedding 服务（第 6 周）：文本 → 高维向量。

铁律：入库和查询必须用同一个 embedding 模型（维度/语义坐标系一致），换模型要全量 reindex。

设计：
- EmbeddingClient 是 Protocol：业务层只依赖它，测试用 FakeEmbeddingClient（零网络零 torch）。
- 本地 bge 模型惰性单例加载：模块 import 不触发模型下载，第一次调用才加载；
  CPU 推理是阻塞活，async 入口统一 asyncio.to_thread 包一层，不堵事件循环。
"""

import asyncio
import functools
from typing import Protocol

from app.core.config import settings

# 默认本地中文模型；通过环境变量 APP_EMBEDDING_MODEL 可换（换模型必须 reindex！）
DEFAULT_MODEL = "BAAI/bge-small-zh-v1.5"


class EmbeddingClient(Protocol):
    """所有 embedder 的接口契约。dim 是输出向量维度，供向量库初始化时校验。"""

    dim: int

    def embed_texts(self, texts: list[str]) -> list[list[float]]: ...

    async def aembed_texts(self, texts: list[str]) -> list[list[float]]: ...

    async def aembed_query(self, text: str) -> list[float]: ...


class LocalBGEEmbeddingClient:
    """sentence-transformers 本地模型（CPU 可跑，国内走 hf-mirror 下载）。"""

    def __init__(self, model_name: str | None = None) -> None:
        self.model_name = model_name or settings.embedding_model
        self._model = None  # 惰性加载：测试 import 本模块不会拉起 torch/下载模型

    @functools.cached_property
    def dim(self) -> int:
        return int(self._get_model().get_sentence_embedding_dimension())

    def _get_model(self):
        if self._model is None:
            # 延迟导入：没用到本地模型时（如测试注入 Fake）不必付 torch 加载成本
            from sentence_transformers import SentenceTransformer

            self._model = SentenceTransformer(self.model_name)
        return self._model

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        model = self._get_model()
        vectors = model.encode(texts, normalize_embeddings=True)
        return vectors.tolist()

    async def aembed_texts(self, texts: list[str]) -> list[list[float]]:
        # CPU 阻塞活丢线程池，别卡住 asyncio 事件循环
        return await asyncio.to_thread(self.embed_texts, texts)

    async def aembed_query(self, text: str) -> list[float]:
        vectors = await self.aembed_texts([text])
        return vectors[0]


class FakeEmbeddingClient:
    """测试替身：不打网络不加载模型。

    用确定性的 hash 造稀疏向量，保证同一文本向量相同、不同文本大概率不同，
    余弦近邻行为对单测足够（真实语义质量由周 6 的人工对照实验验证）。
    """

    def __init__(self, dim: int = 64) -> None:
        self.dim = dim
        self.calls: list[list[str]] = []

    def _vector(self, text: str) -> list[float]:
        import math

        vec = [0.0] * self.dim
        for token in (text.strip() or " "):
            h = ord(token) * 2654435761 & 0xFFFFFFFF
            vec[h % self.dim] += 1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        return [self._vector(t) for t in texts]

    async def aembed_texts(self, texts: list[str]) -> list[list[float]]:
        return self.embed_texts(texts)

    async def aembed_query(self, text: str) -> list[float]:
        return self._vector(text)


_client: EmbeddingClient | None = None


def get_embedding_client() -> EmbeddingClient:
    """进程级单例（和 llm.get_llm_client 同一模式）。"""
    global _client
    if _client is None:
        _client = LocalBGEEmbeddingClient()
    return _client


def override_embedding_client(client: EmbeddingClient | None) -> None:
    """测试/换模型时重置单例（传 None 恢复默认惰性加载）。"""
    global _client
    _client = client
