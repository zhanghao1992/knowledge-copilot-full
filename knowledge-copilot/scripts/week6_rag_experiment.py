"""第 6 周对照实验：裸 LLM vs RAG，以及跨用户隔离（真实 bge + 真实 Chroma + 真实 DeepSeek）。

验证的学习结论：
1. 裸 LLM 没见过公司内部资料，对「入职发什么电脑、年假几天」只能编造或说不知道；
   RAG 先从向量库检索到手册片段再让模型基于片段回答，能答出私有事实并给出 sources。
2. 多租户隔离：向量检索必须带 owner_id 过滤，用户 B 一条资料都没传，
   问同样的问题必须 hit_count=0、拒答——检索结果串用户是 RAG 最严重的安全事故。
3. 输入边界：空问题返回 422（Pydantic 校验，等价前端用 Zod 校验表单）。

实验手法：不重新造轮子，用 FastAPI 的 TestClient 在进程内打真实 HTTP 路由，
但把数据库换成临时 SQLite 文件、Chroma 换成临时目录，embedding 和 LLM 都走真实服务，
所以看到的是「线上同一条链路」，只是数据沙箱化，跑完不留垃圾。

跑法（在项目根目录 knowledge-copilot/；模型缓存在项目内 .hf-cache；
LLM key/base_url 从 .env 的 APP_LLM_API_KEY 等读取，会花真实 token 费用）：
    export UV_CACHE_DIR="$PWD/.uv-cache"
    HF_HOME="$PWD/.hf-cache" HF_ENDPOINT=https://hf-mirror.com \
    uv run python scripts/week6_rag_experiment.py
    # 若提示 ModuleNotFoundError: app，前面加 PYTHONPATH=.

怎样算实验通过：
- [裸 LLM] 答不出/乱编 12 天年假、M4 MacBook 等私有事实；
  [RAG] 三个问题都答对数字，hit_count>0 且 sources 指向「秘银员工手册」；
- 用户 B 的跨租户检索打印 hit_count=0（脚本内有 assert，失败会直接抛错）；
- 空问题打印 HTTP 422，最后打印「实验完成」与临时目录路径。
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
# 选这些数字（12 天年假、M4/24GB、5000 元、3 月 31 日）的目的：
# 它们不太可能出现在模型预训练语料里，答对了才能证明知识确实来自检索，而非模型背过。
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

# 三个问题分别对应手册的设备/年假/报销小节，且答案都含具体数字，方便肉眼判分
QUESTIONS = [
    "秘银科技入职发什么电脑？什么配置？",
    "年假有几天？没休完怎么办？",
    "报销单需要谁签字？",
]


def main() -> None:
    """搭临时数据沙箱 → 起 TestClient → 上传手册 → 裸 LLM/RAG 对照 → 隔离与边界断言。"""
    # mkdtemp 建一个系统临时目录（重启可删）；数据库文件和 chroma 都放里面
    tmp = Path(tempfile.mkdtemp(prefix="kc-w6-exp-"))
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp/'exp.db'}",
        # check_same_thread：允许跨线程用同一连接（TestClient 端口转发需要）；
        # timeout=10：SQLite 写锁等待秒数，避免后台线程抢锁立刻报错
        connect_args={"check_same_thread": False, "timeout": 10},
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _pragma(conn, _r):
        """每个新 SQLite 连接打开时设置 PRAGMA（配置必须逐连接生效）。"""
        cur = conn.cursor()
        # WAL：读写不互斥的日志模式，TestClient 的同步/异步线程并发时更不容易锁库
        cur.execute("PRAGMA journal_mode=WAL")
        # SQLite 默认不强制外键！必须手动打开，删用户才能级联删掉文档
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Session = async_sessionmaker(engine, expire_on_commit=False)

    async def _get_db():
        """替换线上 get_db 依赖：首次用时自动建表，请求结束随会话一起提交。

        FastAPI dependency_overrides 类比 React 测试里往 Context 注入假 provider，
        应用代码一行不改，路由拿到的数据库就被换成这个临时库。
        """
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with Session() as session:
            async with session.begin():
                yield session

    # 下面四行是「换数据源但不换业务逻辑」的核心：
    app.dependency_overrides[get_db] = _get_db                   # 关系库 → 临时 SQLite
    app.dependency_overrides[get_session_factory] = lambda: Session
    override_embedding_client(LocalBGEEmbeddingClient())         # embedding → 真实本地 bge
    override_vector_store(ChromaVectorStore(str(tmp / "chroma")))  # 向量库 → 临时 chroma 目录

    try:
        # with TestClient：在进程内跑完整 ASGI 应用（路由/依赖/鉴权全是真的），
        # 只是不走真实网卡；类比前端测试里的 MemoryRouter + 包裹 Provider 渲染。
        with TestClient(app) as c:
            def register_and_login(email: str) -> str:
                """注册（可能已存在）再登录，返回该用户的 JWT；失败则 raise 中止脚本。"""
                # 注册返回 UserOut（不含 token），重复运行时邮箱可能已在，统一走登录拿 token
                c.post(
                    "/api/v1/auth/register",
                    json={
                        "email": email,
                        "password": "password123",
                        "name": email.split("@")[0].title(),
                    },
                )
                r = c.post(
                    "/api/v1/auth/login",
                    json={"email": email, "password": "password123"},
                )
                # 非 2xx 直接抛异常，避免拿着坏 token 继续跑造成误判
                r.raise_for_status()
                return r.json()["access_token"]

            # 用户 A：上传私有资料；用户 B：什么都没有（B 是跨租户攻击的对照组）
            token_a = register_and_login("alice@x.com")
            token_b = register_and_login("bob@x.com")
            # 两个 Authorization 头，和前端 fetch 手写的 'Bearer ' + token 完全一样
            ha = {"Authorization": f"Bearer {token_a}"}
            hb = {"Authorization": f"Bearer {token_b}"}

            # 上传即触发真实链路：切块 → bge 向量化 → 写 Chroma（带 alice 的 owner_id）
            r = c.post(
                "/api/v1/documents",
                headers=ha,
                json={"title": "秘银员工手册", "content": PRIVATE_DOC},
            )
            r.raise_for_status()
            print(f"[上传] status={r.json()['status']}")

            # 主对照：同一问题分别问裸聊接口和 RAG 接口，只换端点，输入保持一致
            for q in QUESTIONS:
                print("\n" + "=" * 78)
                print("Q:", q)

                # 裸 LLM：问题直接进模型，没有任何公司资料，靠的是预训练记忆
                r1 = c.post("/api/v1/chat", headers=ha, json={"message": q})
                r1.raise_for_status()
                print("\n[裸 LLM]")
                print(r1.json()["answer"].strip())

                # RAG：服务端先向量检索 → 把命中片段拼进 prompt → 模型「开卷考试」
                r2 = c.post("/api/v1/rag/ask", headers=ha, json={"question": q})
                r2.raise_for_status()
                d2 = r2.json()
                # hit_count=检索命中的片段数；distance 是向量距离（越小越相似）
                print(f"\n[RAG] hit_count={d2['hit_count']}")
                print(d2["answer"].strip())
                # sources 是「引用出处」：生产 RAG 必须可溯源，用户才能判断答案靠不靠谱
                print("[sources]", [
                    f"{s['title']}#chunk{s['chunk_idx']}(dist={s['distance']})"
                    for s in d2["sources"]
                ])

            # 跨用户隔离：B 的库里没有任何资料，必须命中 0 且拒答。
            # 原理：向量查询的 WHERE 条件除了向量近似还必须带 owner_id=当前用户，
            # 否则就是把 A 的私有知识泄漏给 B（比普通越权读一条记录影响面更大）。
            print("\n" + "#" * 78)
            q = "秘银科技入职发什么电脑？"
            r = c.post("/api/v1/rag/ask", headers=hb, json={"question": q})
            r.raise_for_status()
            d = r.json()
            print(f"[用户 B 跨租户检索] hit_count={d['hit_count']}（期望 0）")
            print("回答：", d["answer"].strip())
            # assert：不满足预期就让脚本以异常退出，实验结果无法被「看着差不多」糊弄
            assert d["hit_count"] == 0, "属主隔离失效！"

            # 边界：空问题 422（请求体 schema 校验在进路由函数前就被 FastAPI 拒绝）
            r = c.post("/api/v1/rag/ask", headers=ha, json={"question": ""})
            print(f"\n[边界] 空问题 -> HTTP {r.status_code}（期望 422）")
            assert r.status_code == 422

        print("\n实验完成，临时目录：", tmp)
    finally:
        # 收尾必须做：解除依赖/单例替换，否则同进程后续代码会误用这套临时沙箱
        app.dependency_overrides.clear()
        override_embedding_client(None)
        override_vector_store(None)


if __name__ == "__main__":
    main()
