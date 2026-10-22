"""第 6 周对照实验：裸 LLM vs RAG，以及跨用户隔离（真实 bge + 真实 Chroma + 真实 DeepSeek）。

跑法（模型缓存在项目内 .hf-cache；LLM key/base_url 从 .env 读）：
    HF_HOME="$PWD/.hf-cache" HF_ENDPOINT=https://hf-mirror.com \
    uv run python scripts/week6_rag_experiment.py

只把数据库和 Chroma 目录隔离开（临时目录），embedding 与 LLM 全部走真实服务。
"""

import tempfile
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.deps import get_db
from app.db import get_session_factory
from app.main import app
from app.models import Base
from app.services.embedding import (
    LocalBGEEmbeddingClient,
    override_embedding_client,
)
from app.services.vector_store import ChromaVectorStore, override_vector_store

# --- 一篇编造的公司内部资料，含只有喂进去才知道的"私有事实" ---
PRIVATE_DOC = """# 秘银科技员工手册（2026 版）

## 年假
入职满一年的员工每年享有 12 天带薪年假，不满一年按入职月份折算，每月折算 1 天。
年假当年未休完可顺延到次年 3 月 31 日，逾期自动作废。

## 报销
差旅报销单必须同时有直属上级和财务负责人两人审批签字，缺一不可，否则财务不予打款。
单笔超过 5000 元的报销还需要部门总监邮件预审批。

## 入职设备
新员工入职统一配发 14 英寸 MacBook Pro，M4 芯片，24GB 内存；数据岗额外配一台 27 寸 4K 显示器。
设备三年更换一次，损坏赔偿按剩余月份折旧。

## 内部系统
VPN 地址是 https://vpn.mithril-example.internal，初始密码由 IT 在入职当天当面交付，
首次登录必须改密码，密码至少 12 位且包含大小写字母和数字。
"""

QUESTIONS = [
    "秘银科技入职发什么电脑？什么配置？",
    "年假有几天？没休完怎么办？",
    "报销单需要谁签字？",
]


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="kc-w6-exp-"))
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp/'exp.db'}",
        connect_args={"check_same_thread": False, "timeout": 10},
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _pragma(conn, _r):
        cur = conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Session = async_sessionmaker(engine, expire_on_commit=False)

    async def _get_db():
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with Session() as session:
            async with session.begin():
                yield session

    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[get_session_factory] = lambda: Session
    override_embedding_client(LocalBGEEmbeddingClient())
    override_vector_store(ChromaVectorStore(str(tmp / "chroma")))

    try:
        with TestClient(app) as c:
            def register_and_login(email: str) -> str:
                # 注册返回 UserOut（不含 token），重复运行时邮箱可能已在，统一走登录拿 token
                c.post(
                    "/api/v1/auth/register",
                    json={"email": email, "password": "password123", "name": email.split("@")[0].title()},
                )
                r = c.post(
                    "/api/v1/auth/login",
                    json={"email": email, "password": "password123"},
                )
                r.raise_for_status()
                return r.json()["access_token"]

            # 用户 A：上传私有资料；用户 B：什么都没有
            token_a = register_and_login("alice@x.com")
            token_b = register_and_login("bob@x.com")
            ha = {"Authorization": f"Bearer {token_a}"}
            hb = {"Authorization": f"Bearer {token_b}"}

            r = c.post(
                "/api/v1/documents",
                headers=ha,
                json={"title": "秘银员工手册", "content": PRIVATE_DOC},
            )
            r.raise_for_status()
            print(f"[上传] status={r.json()['status']}")

            for q in QUESTIONS:
                print("\n" + "=" * 78)
                print("Q:", q)

                r1 = c.post("/api/v1/chat", headers=ha, json={"message": q})
                r1.raise_for_status()
                print("\n[裸 LLM]")
                print(r1.json()["answer"].strip())

                r2 = c.post("/api/v1/rag/ask", headers=ha, json={"question": q})
                r2.raise_for_status()
                d2 = r2.json()
                print(f"\n[RAG] hit_count={d2['hit_count']}")
                print(d2["answer"].strip())
                print("[sources]", [
                    f"{s['title']}#chunk{s['chunk_idx']}(dist={s['distance']})"
                    for s in d2["sources"]
                ])

            # 跨用户隔离：B 的库里没有任何资料，必须命中 0 且拒答
            print("\n" + "#" * 78)
            q = "秘银科技入职发什么电脑？"
            r = c.post("/api/v1/rag/ask", headers=hb, json={"question": q})
            r.raise_for_status()
            d = r.json()
            print(f"[用户 B 跨租户检索] hit_count={d['hit_count']}（期望 0）")
            print("回答：", d["answer"].strip())
            assert d["hit_count"] == 0, "属主隔离失效！"

            # 边界：空问题 422
            r = c.post("/api/v1/rag/ask", headers=ha, json={"question": ""})
            print(f"\n[边界] 空问题 -> HTTP {r.status_code}（期望 422）")
            assert r.status_code == 422

        print("\n实验完成，临时目录：", tmp)
    finally:
        app.dependency_overrides.clear()
        override_embedding_client(None)
        override_vector_store(None)


if __name__ == "__main__":
    main()
