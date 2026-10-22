# 第 4 周 · ORM、数据库迁移、认证与授权

> 上周你手写 SQL，已经理解表、关系、索引、事务。本周上两件生产工具：**ORM**（用 Python 对象操作数据库，少拼字符串、防注入）和**迁移**（表结构也要版本管理）。
> 然后攻克前端最陌生、但 AI 应用同样离不开的安全地基：**密码怎么存、登录态怎么维持（JWT）、认证和授权的区别、怎么防越权**。
> 交付物：users/documents 接真实 Postgres，注册/登录/JWT 保护、文档归属于用户、分页列表、改表走迁移，并亲手做一次越权攻击实验。

---

## 1. 本周目标

- [ ] 理解 ORM 是什么、解决什么（以及它不替你懂 SQL）
- [ ] 用 SQLAlchemy 2 现代类型化写法定义 users/documents 模型与关系
- [ ] 理解 async engine / session 生命周期，用 `Depends` 每请求注入 session
- [ ] 用 ORM 做 CRUD、关系预加载，亲手制造并解决一次 N+1
- [ ] 用 Alembic 生成、升级、回滚迁移；理解为什么表结构变更不能手滑
- [ ] 密码用 argon2 哈希存储（**绝不存明文**），登录校验
- [ ] 理解 token/session/无状态/JWT；登录签发 JWT，受保护接口校验
- [ ] 区分**认证（你是谁）**与**授权（你能干什么）**；实现属主隔离（防 IDOR）
- [ ] 把第 2 周的内存 notes 换成数据库里、带属主的 documents

---

## 2. 概念对照（前端视角）

| 你熟悉的 | 本周后端概念 |
|---|---|
| 一个 TS interface 描述对象形状 | ORM 模型类描述一张表；类的实例 = 一行 |
| `arr.find / push / filter` | ORM 查询/插入，但最终翻译成 SQL 在数据库执行 |
| 手写 fetch URL 字符串 | 手写 SQL 字符串；ORM 像一个"类型安全的数据库客户端" |
| localStorage 存登录标记（不安全但方便） | 服务端签发 token；前端存 token、每次请求带上；服务端无状态校验 |
| 前端守卫路由（未登录跳登录页，可绕过） | 服务端鉴权依赖（**绕不过**，是真正的安全边界） |
| 前端按钮根据角色隐藏 | 隐藏按钮只是 UX；**后端必须再次校验权限** |
| git 管理代码版本 | Alembic 管理**表结构**版本：可升级、可回滚、团队共享 |
| 一个全局 store | 每请求一个 session/事务；engine 才是全局共享的连接池 |

---

## 3. 核心知识（从零讲）

### 3.1 ORM 是什么、为什么用

**ORM（对象-关系映射）**：让你用 Python 类表示表、用对象表示行、用方法/表达式表示查询，ORM 负责翻译成 SQL。

```python
# 手写 SQL（容易拼错、有注入风险）：
await conn.execute(f"SELECT * FROM documents WHERE owner_id = {uid}")  # ❌ 字符串拼接危险

# ORM（参数化、有类型、可重构）：
select(Document).where(Document.owner_id == uid)                      # ✅
```
价值：① 参数化查询，**天然防 SQL 注入**；② 用 Python 类型和 IDE 补全，改字段能全局重构；③ 关系操作对象化；④ 方言差异被屏蔽。
代价：复杂查询可能不如手写 SQL 直观/高效。**原则：ORM 处理 90% 常规 CRUD；周 6 起的向量检索等复杂 SQL 可以用 Core/原生 SQL。懂 SQL（上周）才能用好 ORM。**

### 3.2 安装与引擎

```bash
uv add sqlalchemy alembic asyncpg aiosqlite
uv add "pwdlib[argon2]" pyjwt
```
- `asyncpg`：连 PostgreSQL 的**异步**驱动；`aiosqlite`：SQLite 的异步驱动（本地/测试可继续用 SQLite）。
- 连接串：
  - Postgres：`postgresql+asyncpg://copilot:copilot@localhost:5432/copilot`
  - SQLite：`sqlite+aiosqlite:///./dev.db`
  把它放进 `.env` 的 `APP_DATABASE_URL`。

### 3.3 定义模型（对照上周的 SQL 表）

```python
# app/models.py
from datetime import datetime
from sqlalchemy import String, Text, DateTime, ForeignKey, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

class Base(DeclarativeBase):
    pass

class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(100))
    hashed_password: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    documents: Mapped[list["Document"]] = relationship(
        back_populates="owner", cascade="all, delete-orphan"
    )

class Document(Base):
    __tablename__ = "documents"
    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(500))
    content: Mapped[str] = mapped_column(Text, default="")
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    owner: Mapped["User"] = relationship(back_populates="documents")
```
对照上周：
- `Mapped[int]` + `mapped_column(...)` 就是"Python 类型 + 列定义"二合一（SQLAlchemy 2 现代写法）。
- `ForeignKey("users.id", ondelete="CASCADE")` = 上周的外键 + 级联删除。
- `relationship` 是 ORM 层面的"对象间导航"：`user.documents`、`document.owner`。它本身不是列，靠外键实现。
- `index=True` 给 owner_id、email 建索引（上周学的，别忘外键列常要索引）。

### 3.4 engine 与每请求 session（最重要的生命周期）

```python
# app/db.py
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from app.core.config import settings

engine = create_async_engine(settings.database_url, pool_pre_ping=True, echo=False)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)

async def get_db() -> AsyncSession:
    async with SessionLocal() as session:
        async with session.begin():      # 每个请求一个事务
            yield session                # 成功结束自动 commit；抛异常自动 rollback
```
- **engine**：全局单例，管理连接池（像一个共享的数据库连接管家），应用启动时建一次（放 lifespan）。
- **session**：一次请求/一个工作单元，封装事务和"读到的对象"。**不是线程/并发安全的，必须每请求新建**，绝不能全局共享一个 session。
- `session.begin()`：请求内所有改动在一个事务里，正常返回自动提交，出错自动回滚（呼应上周事务）。
- `expire_on_commit=False`：提交后对象仍可直接读属性（异步模式下避免提交后再访问触发隐式 IO）。

用 FastAPI 依赖注入（第 1 周的 Depends 派上用场）：
```python
@router.get("/documents")
async def list_documents(db: AsyncSession = Depends(get_db),
                         user: User = Depends(get_current_user)):
    ...
```

### 3.5 用 ORM 做 CRUD（放数据层/repository）

```python
# app/crud/document.py
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from app import models, schemas

async def create(db: AsyncSession, owner_id: int, data: schemas.DocumentIn) -> models.Document:
    doc = models.Document(title=data.title, content=data.content, owner_id=owner_id)
    db.add(doc)
    await db.flush()        # 发 INSERT 拿到 id，但还没 commit（事务由 get_db 统一提交）
    return doc

async def list_for_user(db: AsyncSession, owner_id: int, skip: int, limit: int):
    stmt = (select(models.Document)
            .where(models.Document.owner_id == owner_id)
            .order_by(models.Document.id.desc())
            .offset(skip).limit(limit))
    rows = (await db.execute(stmt)).scalars().all()
    total = (await db.execute(
        select(func.count()).select_from(models.Document)
        .where(models.Document.owner_id == owner_id))).scalar_one()
    return rows, total

async def get_for_user(db: AsyncSession, doc_id: int, owner_id: int) -> models.Document | None:
    # 关键：查询条件里就带 owner_id（防越权，见 3.9）
    return (await db.execute(
        select(models.Document).where(
            models.Document.id == doc_id,
            models.Document.owner_id == owner_id,
        ))).scalar_one_or_none()
```
- `flush`：把 SQL 发给数据库（能拿到自增 id）但**仍在事务内**；`commit` 才真正持久化。路由里通常只 flush，让 `get_db` 统一 commit。
- `.scalars().all()` 取模型对象列表；`.scalar_one_or_none()` 取单个或 None。

### 3.6 N+1 问题（必须亲手见一次）

如果这样取"用户列表 + 每个用户的文档"：
```python
users = await ... select(User)        # 1 条查询
for u in users:
    print(u.documents)                # ❌ 每个用户再触发 1 条查询 → 1 + N 条 SQL
```
100 个用户就是 101 次数据库往返，慢且压库。解决：**显式预加载**。
- `selectinload(User.documents)`：再用一条 `IN (...)` 批量把所有文档一次取回来（共 2 条查询，异步友好，常用）。
- `joinedload(User.documents)`：用 JOIN 一次取回（一对多会产生重复行，注意去重）。
```python
from sqlalchemy.orm import selectinload
stmt = select(User).options(selectinload(User.documents))
```
> 异步 ORM 里**不能靠懒加载碰运气**（会报 MissingGreenlet 之类的错）：要关系数据就显式 selectinload/joinedload。开 `echo=True` 能看到实际发出的 SQL，是排查 N+1 的利器。

### 3.7 Alembic：给表结构做版本管理

数据库表结构也会演进（加列、加表、加索引）。不能靠"记得在生产手工 ALTER"。Alembic 把每次结构变更变成一个**可升级、可回滚、可进 git 的迁移文件**（像给 schema 用 git）。

```bash
uvx alembic init -t async alembic          # 生成异步模板
```
配置 `alembic/env.py`：
- `target_metadata = Base.metadata`，并 `import app.models` 让它看到所有模型；
- 数据库 URL 用 `settings.database_url`（别硬编码）。

日常：
```bash
uvx alembic revision --autogenerate -m "create users and documents"
# 生成迁移文件：upgrade() 里是创建，downgrade() 里是回滚——务必人工通读
uvx alembic upgrade head        # 应用到最新
uvx alembic downgrade -1        # 回退一版（验证可回滚！）
```
规则：
- autogenerate 是"模型 vs 数据库现状"的 diff，**会漏判/误判**（枚举、索引名、服务端默认值、约束），每次都要读生成的文件再提交。
- 迁移文件要进 git，团队共享；**生产升级走迁移，绝不手工改表**。
- 每个迁移都应能 downgrade（周 12 部署时"先迁移后发布"靠它）。

### 3.8 认证：密码哈希 + JWT 登录态

#### 为什么不能存明文密码
数据库可能被拖库、日志可能被看到。**存任何形式的明文/可逆加密密码都是事故。** 正确做法是存**密码哈希**：
- 哈希是单向的：无法从哈希还原密码；
- 用专门的慢哈希算法（**argon2id**，或 bcrypt），故意算得慢 + 加盐，让暴力破解/彩虹表成本极高。
- 登录时：把用户这次输入的密码用同样算法算一遍，和库里的哈希**比对**，而不是"解密"。

```python
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher
pwd_hash = PasswordHash((Argon2Hasher(),))

hashed = pwd_hash.hash("用户明文密码")     # 注册时存这个
pwd_hash.verify("用户这次输入", hashed)    # 登录时校验，返回 True/False
```

#### token 与无状态
HTTP 是**无状态**的：服务器默认不记得你上一次请求是谁。登录后怎么认出后续请求？两种主流方案：
1. **服务端 session**：登录后在服务端/Redis 存一条会话，给浏览器一个 sessionId（cookie）。
2. **JWT（JSON Web Token）**：服务端签发一个**自包含的签名 token**，后续请求带上，服务端用密钥验证签名即可认出用户，无需在服务端存会话（易水平扩展）。

JWT 长这样：`xxxxx.yyyyy.zzzzz`（header.payload.signature）。payload 是 base64 编码（**不是加密，谁都能解开看**），所以**绝不能放密码等敏感信息**；签名保证"没被篡改"（改一个字签名就对不上）。

流程：
```
注册：POST /auth/register {email,password,name} → 哈希密码 → 存用户
登录：POST /auth/login {email,password}
        → 查用户、verify 密码 → 成功则签发 access token（payload 含 sub=用户id，设过期 exp）
后续：Authorization: Bearer <token>
受保护接口：Depends(get_current_user) → 解码验签、查 exp、查用户 → 注入 user；失败 401
```

```python
# app/core/security.py（简化版）
import jwt, datetime
from app.core.config import settings

def create_access_token(user_id: int) -> str:
    payload = {"sub": str(user_id),
               "exp": datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=30)}
    return jwt.encode(payload, settings.secret_key, algorithm="HS256")

def decode_token(token: str) -> int:
    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=["HS256"])
        return int(payload["sub"])
    except jwt.ExpiredSignatureError:
        raise AppError("token_expired", "登录已过期", 401)
    except jwt.PyJWTError:
        raise AppError("invalid_token", "无效凭证", 401)
```
```python
# app/api/deps.py
from fastapi import Depends
from fastapi.security import OAuth2PasswordBearer
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")

async def get_current_user(token: str = Depends(oauth2_scheme),
                           db: AsyncSession = Depends(get_db)) -> User:
    user_id = decode_token(token)
    user = await crud.user.get(db, user_id)
    if user is None:
        raise AppError("user_not_found", "用户不存在", 401)
    return user
```
注意把 `secret_key` 放进环境变量（`.env`），用够长的随机值，绝不进 git。

> 前端怎么存 token：httpOnly cookie 更防 XSS 窃取；放内存/localStorage 更常见但要防 XSS。本周后端先支持 Bearer header；这是安全权衡，周 11 会展开。先记住：**token 就是入场券，拿到它的人在有效期内就是那个用户，所以要短有效期、走 HTTPS、别泄露。**

### 3.9 授权与防越权（IDOR）—— 本周安全重点

- **认证 Authentication = 你是谁**（登录、校验 token）。
- **授权 Authorization = 你能干什么**（这条数据是不是你的、你有没有这个角色）。

只做认证不够。看这个危险写法：
```python
@router.get("/documents/{doc_id}")
async def get_doc(doc_id: int, db = Depends(get_db), user = Depends(get_current_user)):
    return await crud.document.get(db, doc_id)   # ❌ 只按 id 查，不看属主！
```
攻击者登录自己的账号后，把 URL 里的 id 从 5 改成 6、7、8……就能读别人的文档。这叫 **IDOR（不安全的直接对象引用）**，是真实高发漏洞。

正确做法：**查询/修改时永远带上属主条件**，属主不匹配就当作"不存在"：
```python
doc = await crud.document.get_for_user(db, doc_id, owner_id=user.id)  # WHERE id=? AND owner_id=?
if doc is None:
    raise AppError("document_not_found", "文档不存在", 404)   # 注意是 404，不泄露"存在但不是你的"
```
- 属主身份**只来自服务端校验过的 token（user.id）**，绝不信任前端/请求体传的 owner_id/user_id——否则用户自己传个别人的 id 就越权了。
- 更细的权限用**角色（RBAC）**：给 users 加 `role`（user/admin）。做一个 `require_role("admin")` 依赖，敏感操作（管理后台、看全站数据）要求 admin。前端隐藏按钮只是体验，**后端这道校验才是真的**。
- 删除/更新接口同理，一律 `where id=? and owner_id=?`。

---

## 4. 练习清单（在 knowledge-copilot 真做）

- [ ] `.env` 配 Postgres 连接串；写 User/Document 模型（含关系、外键级联、owner_id 索引）
- [ ] 在 lifespan 创建 engine；实现 `get_db` 依赖
- [ ] Alembic init + autogenerate 迁移，`upgrade head` 建表，用 psql/表结构工具确认；`downgrade -1` 再 upgrade 验证可回滚
- [ ] 实现注册（argon2 哈希）、登录（verify + 签 JWT），在 `/docs` 用 Authorize 带 token
- [ ] 写 `get_current_user` 依赖；把 documents 全部接口加上登录保护
- [ ] 文档 CRUD 接数据库：创建（属主=当前用户）、我的文档分页列表（含 total）、详情、PATCH、DELETE
- [ ] **越权实验（必做）**：A、B 两个账号；用 A 的 token 访问 `/documents/{B的id}`，确认返回 404；尝试在创建请求体里塞 `owner_id: B`，确认被忽略（属主只取自 token）
- [ ] 制造 N+1：加一个"用户列表带文档数/文档"接口用关系懒加载，开 `echo=True` 数 SQL；改 `selectinload` 或聚合 `COUNT` 后对比 SQL 条数
- [ ] 加 `role` 列和一个仅 admin 可访问的接口（如用户列表），普通用户访问得到 403
- [ ] 给 documents 写测试（可用 SQLite 内存库或测试库 fixture）：注册→登录→建文档→分页→越权被拒
- [ ] 记录踩坑到 `WEEK4-NOTES.md`（session、迁移、JWT 各至少一条）

测试里拿到 token 的套路：
```python
def auth(client, email="a@x.com", password="pw123456"):
    client.post("/api/v1/auth/register", json={"email": email, "password": password, "name": "A"})
    r = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}
```

---

## 5. 常见坑（规则 + 原因）

1. **明文/可逆方式存密码**——拖库即全员泄露。原因：哈希应单向且抗暴力。用 argon2/bcrypt，登录只比对哈希。
2. **JWT payload 放敏感信息**——payload 仅 base64，任何人可解开。原因：JWT 靠签名防篡改，不防阅读。只放非敏感标识（user id、过期时间）。
3. **密钥写死/进 git/过短**——能被伪造任意用户 token。原因：签名密钥是信任根。放环境变量、足够随机、可轮换。
4. **信任请求体里的 user_id/owner_id**——直接导致越权。原因：客户端输入不可信。身份只从验签后的 token 取。
5. **查询只按 id 不按属主（IDOR）**——改 id 就能读别人数据。原因：缺少属主条件。所有资源查询/写操作都加 `owner_id`。
6. **越权时返回 403 + "这是别人的"**——泄露资源存在性，便于枚举。原因：信息泄露。属主不匹配返回 404 当作不存在。
7. **全局共享一个 session / 异步里用懒加载**——并发错乱或 MissingGreenlet。原因：session 非并发安全、懒加载需隐式 IO。每请求一个 session，关系用 selectinload。
8. **忘了 await / flush 与 commit 分不清**——拿不到 id 或数据没落库。原因：execute 是协程；flush 在事务内发 SQL，commit 才持久化。
9. **盲信 alembic autogenerate**——漏掉索引/枚举/默认值。原因：它只是 diff 工具。每次通读 upgrade 和 downgrage，且确保能回滚。
10. **生产手改表 / 迁移不进 git**——环境之间结构漂移、无法回滚。原因：结构变更需要可审计可重现。一律迁移 + 代码评审。
11. **不防 SQL 注入地拼字符串**——用户输入里的 `'; DROP TABLE ...` 会被执行。原因：字符串拼接把数据当代码。用 ORM/参数化（值永远作为参数传递）。
12. **前端隐藏按钮就当授权了**——直接调接口就绕过。原因：前端控制可被绕过。授权必须在服务端每个受保护接口强制。

---

## 6. 自测题（能讲清再进第 5 周）

1. ORM 解决了什么问题？它和手写 SQL 的关系是什么？为什么"会 SQL"仍然重要？
2. engine 和 session 的区别？为什么 session 必须每请求一个、engine 全局共享？
3. `flush` 和 `commit` 的区别？`get_db` 为什么用 `session.begin()` 包一层？
4. 什么是 N+1？它为什么慢？selectinload 和 joinedload 怎么解决？为什么异步 ORM 不能依赖懒加载？
5. Alembic 解决什么问题？为什么 autogenerate 生成的迁移必须人工 review？为什么要验证 downgrade？
6. 为什么不能存明文密码？argon2 哈希为什么能验证登录却不能反推密码？"加盐"和"算得慢"分别防什么？
7. HTTP 是无状态的，JWT 如何让服务端认出你？JWT 的三段各是什么？为什么 payload 不能放密码？签名防什么、不防什么？
8. 认证和授权的区别？用 IDOR 例子说明"登录了但仍可能越权"。
9. 为什么 owner_id 只能来自 token 而不能来自请求体？越权命中时为什么返回 404 而不是 403？
10. 从注册到访问受保护接口，完整画出请求流和服务端每一步校验。

---

## 7. 拓展阅读（不阻塞主线）

- SQLAlchemy 2.0 文档（ORM 快速入门、asyncio、关系加载）：https://docs.sqlalchemy.org/
- Alembic 教程：https://alembic.sqlalchemy.org/
- OWASP 密码存储备忘单（argon2/bcrypt 参数选择）
- JWT 介绍（jwt.io）；OWASP Top 10（A01 访问控制失效，IDOR 属于此）
- RBAC vs ABAC（进阶授权模型）；refresh token / token 轮换（周 11 再深化）
- SQL 注入：OWASP SQL Injection（理解参数化为什么安全）

> 后端地基到此成型。下一周进入真正的 AI 核心：[week5-first-llm-api.md](./week5-first-llm-api.md) —— 裸调 DeepSeek，搞懂 messages、token、流式与结构化输出。
