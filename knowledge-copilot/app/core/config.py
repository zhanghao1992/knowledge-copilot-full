"""应用配置：全部从环境变量 / .env 读取（对应 NestJS 的 ConfigModule）。

前端类比：类似 Vite 的 import.meta.env——代码只声明「需要哪些配置、默认值是什么」，
具体值由运行环境注入；区别是服务端环境变量不会打包进任何产物，密钥可以安全放这里，
而前端 env 会进 bundle，只能放非密的公开配置。
分层位置：core 横切件，全项目通过 `from app.core.config import settings` 读同一个单例。
"""

from typing import Literal

from dotenv import load_dotenv
from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# 先把 .env 注入进程环境（默认 override=False：真实环境变量优先）。
# 必须在下方 Settings() 实例化之前执行：HF_ENDPOINT 这类无 APP_ 前缀的变量，
# pydantic-settings 只会装进 Settings 对象、不会写进 os.environ，而 sentence-transformers
# 底层的 huggingface_hub 只认真实环境变量（国内走 hf-mirror，避免启动时连 HF 官方站超时）。
load_dotenv()


class Settings(BaseSettings):
    """类型化配置：声明字段即自动从 APP_ 前缀的环境变量/.env 读取并转换类型。

    env_file：额外读项目根的 .env；env_prefix：database_url 字段对应 APP_DATABASE_URL；
    extra="ignore"：.env 里多出的变量（如 HF_ENDPOINT）不报错、只忽略。
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="APP_",
        extra="ignore",
    )

    # 运行环境（dev / prod 等）；prod 会触发本类末尾的 fail-fast 校验
    environment: str = "dev"

    # CORS 允许的前端来源（生产环境通过 .env 精确指定真实域名，不要用 ["*"] 配凭证）
    # 用环境变量覆盖时写 JSON：APP_CORS_ORIGINS='["https://a.com","https://b.com"]'
    cors_origins: list[str] = [
        "http://localhost:5173",
        "http://localhost:5174",
    ]

    # 数据库（第 4 周 SQLAlchemy 接入；本地 Postgres 走 compose，测试用 SQLite 内存库）
    database_url: str = (
        "postgresql+asyncpg://copilot:copilot@localhost:5432/knowledge-copilot"
    )

    # JWT 签名密钥（信任根）：只从环境变量/.env 读，绝不写死、绝不进 git
    secret_key: str = "dev-only-change-me"
    access_token_expire_minutes: int = 30

    # LLM（第 5 周接入；OpenAI 兼容端点，可换 DeepSeek/火山/智谱/本地 vLLM）
    llm_api_key: str = ""
    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_model: str = "deepseek-chat"

    # Embedding（第 6 周）：本地 bge 小模型。换模型名 = 换语义坐标系，必须全量 reindex
    embedding_model: str = "BAAI/bge-small-zh-v1.5"
    # Chroma 持久化目录（相对项目根，运行 uvicorn 的目录）
    vector_db_path: str = "./chroma_db"
    # 第 7 周：BM25 关键词索引的语料落盘文件（索引本身可由语料重建，只存语料）
    keyword_index_path: str = "./data/bm25_corpus.json"

    # 向量库后端开关。W11 交付可切换骨架（PgVectorStore + DDL / 搬迁脚本 +
    # 离线单测）；W12 已接真实执行器（app/services/pg_executor.py，psycopg3），
    # compose 换 pgvector/pgvector:pg18 镜像，真库 A/B 与内存精确基线持平
    # （scripts/week12_pgvector_ab.py，Recall@4/MRR 1.0 持平）。
    # 默认仍 chroma：本地切换需显式 APP_VECTOR_BACKEND=pgvector，
    # 且要求 document_chunks 表已灌数据（先跑 week11_pgvector_migrate --apply）。
    # 切到 pgvector 连不上库 / 表不存在时让错误直接冒出，绝不静默回退 Chroma——
    # 静默回退会让人误以为向量已写进 pgvector（课程 §3.5「静默降级」坑）。
    vector_backend: Literal["chroma", "pgvector"] = "chroma"
    # 必须与 embedding_model 的输出维度一致（bge-small-zh-v1.5 = 512）；
    # 换模型要重建表 + 全量 reindex，只改数字会让新旧向量混在一个空间里。
    pgvector_dimensions: int = 512
    pgvector_table: str = "document_chunks"

    # 第 11 周接口 / 第 12 周接云：noop（默认，零存储零上报）、memory（本地排查）、
    # langfuse（云免费档，langfuse 5.x 走 OTel OTLP 上报）。切到 langfuse 而缺
    # 凭据时启动直接报错，绝不静默降级；凭据只从环境变量读，不进 git / CI。
    tracing_backend: Literal["noop", "memory", "langfuse"] = "noop"
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    # SDK 5.x 参数名是 base_url；EU 云默认，US 云换 https://us.cloud.langfuse.com
    langfuse_host: str = "https://cloud.langfuse.com"
    # 生产可按流量降采样（0.0~1.0），由 SDK 层决定是否导出，业务埋点不变
    langfuse_sample_rate: float = 1.0
    # 提示词版本号随每次 prompt 变更递增，trace 里带版本才能做「改 prompt 前后」对照
    prompt_version: str = "w11-v1"

    # 第 9 周：LangGraph checkpoint 的 SQLite 文件。开发用文件持久化（进程重启能恢复），
    # 生产应换 PostgresSaver 与业务库同实例；内存版 saver 重启即丢，不能上线。
    graph_checkpoint_db: str = "./.checkpoints/graph.db"

    # 第 7 周：cross-encoder 重排。默认关闭——用 eval 数字证明有收益再开（多一次模型计算）
    rerank_enabled: bool = False
    rerank_model: str = "BAAI/bge-reranker-v2-m3"

    # 第 7 周：混合检索的相关性门槛（经验值，按 bge-small-zh + eval 语料校准；
    # 换 embedding 模型必须用 evals/rag_qa.jsonl 重新校准）。
    # 向量余弦距离上限（越小越严，真实 bge 相关问题约 0.2~0.35，无答案噪声 0.45+）；
    # BM25 分下限（大库口径，常见词碰巧命中约 1~2，实义词命中 4+）。
    # 注意 BM25 绝对分量纲随语料规模漂移（IDF/avgdl 依赖文档数）：线上在
    # keyword_index.adaptive_min_score 里按 owner 文档数从 1.5 线性收敛到这里的 3.0，
    # 否则单文档小库里的错误码命中（实测 2.77 分）会被固定 3.0 误杀。
    vector_max_distance: float = 0.40
    keyword_min_score: float = 3.0

    @model_validator(mode="after")
    def _fail_fast_in_production(self) -> "Settings":
        """生产环境必须显式配置安全项；忘配时宁可启动失败，也不静默用开发默认值。

        弱默认密钥签出的 JWT 能被任何人伪造，是典型的「该 fail-fast 却静默降级」。
        """

        if self.environment == "prod":
            problems = []
            if self.secret_key == "dev-only-change-me":
                problems.append("APP_SECRET_KEY 仍是开发默认值")
            if any("localhost" in origin for origin in self.cors_origins):
                problems.append("APP_CORS_ORIGINS 仍包含 localhost")
            if problems:
                raise ValueError(f"生产环境配置不安全，拒绝启动：{'；'.join(problems)}")
        return self


# 模块级单例：import 时一次性读环境并完成校验，之后全项目共享这一个对象
settings = Settings()
