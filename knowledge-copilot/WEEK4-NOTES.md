# 第 4 周学习笔记 · ORM 与认证授权

> 主线：把第 2 周的内存 notes 换成真数据库的 `documents`，加上注册/登录/JWT/属主隔离。
> 本文只记**踩过的坑和关键机制**，操作步骤看 [README](README.md)。

## 一、会话与事务（session）

### 坑 1：SQLAlchemy 2 的 async 必须装 asyncio extra
只 `uv add sqlalchemy` 后，`from sqlalchemy.ext.asyncio import ...` 直接报：

```
ImportError: The SQLAlchemy asyncio module requires that the Python 'greenlet'
library is installed. ... use the 'sqlalchemy[asyncio]' install target
```

解决：`uv add "sqlalchemy[asyncio]"`（会带上 greenlet）。asyncpg、aiosqlite 也要单独装。

### 坑 2：模块级 `crud.user` 不存在
路由里写 `crud.user.get_by_email(...)`，但 `app/crud/__init__.py` 只有一行 docstring，
Python 不会因为同目录有 `user.py` 就自动挂成属性 —— 报
`AttributeError: module 'app.crud' has no attribute 'user'`。
要么 `from app.crud import user`，要么在 `app/crud/__init__.py` 显式
`from app.crud import document, user`。

### 关键设计：一个请求一个 session + 一个事务
`get_db()` 用 `async with session.begin()` 包住 `yield`：

- 路由/CRUD 里只 `flush()`（把 SQL 发出去、拿到自增 id、触发约束），**不 commit**；
- 依赖退出时统一 commit，出异常自动 rollback。
- 好处：一个请求内多个写操作要么全成要么全撤；路由不散落 commit/rollback。
- `expire_on_commit=False`：提交后对象属性不过期，否则提交后再读属性会触发一次
  异步懒加载，而 async 下懒加载直接抛 `MissingGreenlet`。

**坑 3（async 专属）：异步 session 里碰懒加载关系会炸。**
在 `await` 的协程里直接读 `user.documents` 会抛 `MissingGreenlet`——同步 ORM 可以
"用时再查"，异步 ORM 不知道在哪个 await 点发 SQL。两条正路：
- 提前声明 eager loading：`select(User).options(selectinload(User.documents))`；
- 或干脆写成聚合 SQL（JOIN + COUNT），不需要取回文档行。

### 坑 4：测试用 SQLite，必须 StaticPool 或文件库
内存 SQLite (`:memory:`) 每条连接看到的是不同的空库；而 TestClient 的请求在另一个
线程/连接上，建的表对路由不可见。解法二选一：
- 内存库 + `poolclass=StaticPool`（所有连接复用同一底层连接）；
- 临时文件库（本项目最终用这个，因为提升 admin 的测试要从独立引擎连同一份数据）。
另外 SQLite 连接要给 `connect_args={"check_same_thread": False}`。

### 坑 5：种子脚本不能假设自增 id 从 1 连续
N+1 脚本在**已用过的 Postgres 库**上跑时，序列已经推进，新用户 id 不是 1..5，
用硬编码 `owner_id=i` 插文档直接外键违约。正解：
`insert(...).returning(User.id)` 拿回真实主键再用。**主键只当不透明标识，永不假设其值。**

## 二、迁移（Alembic）

### 关键流程：autogenerate 只是"草稿"，必须人工通读
`alembic revision --autogenerate` 对比 `Base.metadata` 与数据库现状生成脚本，
但它看不到表名/列名的语义改动、数据迁移、以及它不认识的对象。生成后逐行检查
`upgrade()`/`downgrade()`，再提交。我们的第一版迁移核对点：
- `users.email` 唯一索引、`documents.owner_id` 普通索引都生成了；
- 外键带上了 `ondelete='CASCADE'`；
- `created_at` 的 server_default 是跨库通用的 `CURRENT_TIMESTAMP`（不是 PG 专有的 now()）。

连接串不放 `alembic.ini`，而在 `alembic/env.py` 里
`config.set_main_option("sqlalchemy.url", settings.database_url)`，跟应用共用一份配置。
同时必须 `import app.models`，否则模型没注册到 metadata，autogenerate 看不见任何表。

SQLite 的 ALTER 能力弱，env.py 里按方言开 `render_as_batch=True`（重建表方式改列）。

**坑 6：Postgres 18 镜像的数据目录约定变了。** 本地只有 `postgres:latest`（实为 PG18），
compose 把卷挂在旧路径 `/var/lib/postgresql/data` 时容器直接退出（提示 18+ 改为
版本化子目录布局）。改成挂 `/var/lib/postgresql` 并 `down -v` 清掉旧卷后正常。
（学习环境用 latest 无碍；真实项目 pin 精确大版本如 `postgres:16`。）

**坑 7：端口冲突要看清是谁占的。** 本机 5432 被另一个项目的 `taskflow-postgres`
容器占用，没有去停别人的容器，而是把本项目映射到宿主机 **5434**，同步改 `.env`/
`.env.example` 的 `APP_DATABASE_URL`。8000 端口同理被占，uvicorn 换 `--port 8010`。

回滚闭环已验证：`upgrade head` → psql 看表/索引/外键 → `downgrade -1`（表全消失）
→ 再 `upgrade head`（恢复），`alembic current` 停在 head。

## 三、密码、JWT 与授权

### argon2 而不是 MD5/SHA256
`pwdlib` 的 `Argon2Hasher`：注册时 `hash_password` 存哈希，登录时 `verify_password`
比对。哈希自带随机盐，同一密码两次哈希结果不同；argon2 是刻意慢的 KDF，抗暴力破解。
库里只有 `hashed_password`，`UserOut` 用 pydantic 白名单出参，测试断言响应里
**绝不出现** hashed_password。

### JWT 的边界：payload 只防篡改，不防偷看
- token 三段 `header.payload.signature`，payload 是 base64url **明文编码**，谁拿到都能
  解码看内容，所以绝不能放密码等敏感信息；
- 签名（HS256 + `APP_SECRET_KEY`）只保证"没被改过"。密钥是信任根，必须走环境变量，
  绝不进 git（`.env` 已 gitignore）。
- 我们只在 payload 放 `sub=用户id` 和 `exp`。

### 坑 8：时钟与过期
`exp` 用 UTC 时间戳。解析时区分两类错误：`ExpiredSignatureError` → 401 `token_expired`
（可引导刷新），其余签名/格式错误 → 401 `invalid_token`。垃圾 token（如 `not.a.jwt`）
必须被拒，已加测试。

### 认证（你是谁） vs 授权（你能干什么）
- `get_current_user`：解 JWT → 查用户 → 注入 `current_user`，解决"登录了吗"。
- `require_role("admin")`：返回一个依赖闭包，角色不符 → 403，解决"有权限吗"。
  闭包在模块级先实例化（`require_admin = require_role("admin")`），避免 ruff B008。

### 坑 9：FastAPI 默认值里调 Depends 触发 ruff B008
`db: AsyncSession = Depends(get_db)` 是 FastAPI 官方写法，但通用 lint 规则 B008 认为
"不要在参数默认值里做函数调用"。在 `pyproject.toml` 给 bugbear 配
`extend-immutable-calls = ["fastapi.Depends", ...]` 消除误报；对自定义工厂
（`require_role("admin")`）则在模块级先建好再传。

## 四、越权（IDOR）——本周重点

IDOR（不安全直接对象引用）：前端传 `document_id`，后端若只按 id 查不校验属主，
登录用户改个 id 就能翻别人数据。三条防线都做了并有测试/脚本验证：

1. **owner_id 永远取自 token，不信请求体。** `DocumentIn` 根本没有 owner_id 字段
   （`extra="ignore"` 兜底），CRUD 用 `current_user.id`。实测 body 里塞 `"owner_id":99999`
   被忽略，落库属主仍是登录用户。
2. **所有按 id 的查询都同时带 owner_id**：`get_for_user(db, doc_id, current_user.id)`。
   命不中就 404。
3. **越权返回 404 而不是 403。** 403 等于告诉攻击者"这个 id 的资源确实存在，只是你没权"，
   可被用来枚举有效 id；统一伪装成 404 `document_not_found`。

配套：登录时"邮箱不存在"和"密码错"返回**完全相同**的 401 `invalid_credentials`，
防止枚举哪些邮箱已注册。

验证方式：
- 自动化测试 `tests/test_documents.py`（建文档 owner_id 注入、A/B 隔离、越权 404、
  PATCH/DELETE 拦截、生命周期）、`tests/test_admin.py`（普通用户 403、匿名 401、
  admin 看到聚合文档数）；
- 真实 HTTP 脚本 `scripts/security_check.sh`，连跑两遍也幂等（注册 409 不影响后续），8/8 通过。

## 五、N+1 查询（实验结论）

`scripts/nplus1_demo.py`，5 个用户共 15 篇文档，用 SQLAlchemy 事件数真实 SQL 条数，
SQLite 和 Postgres 结论一致：

| 写法 | SQL 条数 | 说明 |
|---|---|---|
| 查用户后循环里逐个 COUNT/访问关系 | **6 = 1+N** | 经典 N+1，用户越多往返越多 |
| `selectinload(User.documents)` | **2** | 1 条查用户 + 1 条 `WHERE owner_id IN (...)`，与 N 无关；但会把文档行全取回 |
| `OUTER JOIN + COUNT + GROUP BY` | **1** | 聚合在数据库内完成，只回每用户一个数。`/admin/users` 采用 |

注意 COUNT 配 LEFT JOIN 时数"每用户的文档数"必须 `COUNT(documents.id)` 而不是
`COUNT(*)`：0 篇文档的用户在 LEFT JOIN 后仍占一行（documents 列全 NULL），
`COUNT(*)` 会把这行算成 1（和第 3 周赵六那道题同一个坑）。

## 六、本周产出与验证

- 代码：models / db / crud / security / deps / auth、documents、admin 路由；删除内存 notes。
- 迁移：1 个初始迁移，Postgres 上 upgrade/downgrade 闭环通过，外键级联删除实测通过。
- 测试：**25 passed**（改动前基线 22）；ruff 干净。
- 实验：N+1（6/2/1）、真实 HTTP 越权脚本 8/8。

## 下一周（week5）预告
接 LLM：把 `/echo` 升级成调大模型的对话；届时会用到 `.env` 里预留的
`APP_LLM_API_KEY/BASE_URL/MODEL`，并处理 API key 只在服务端、超时重试、流式等问题。
