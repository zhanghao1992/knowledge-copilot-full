# 第 1 周 · Python + FastAPI 起步 · 自测题参考答案

> 依据 `week1-python-fastapi.md` 撰写。建议先自己作答再对照。

**1. 用你自己的话描述：从浏览器发出请求，到收到 JSON，中间 Uvicorn 和 FastAPI 各做了什么？**

Uvicorn 是 ASGI 服务器（类比 `vite dev` 底层那个 Node 进程），负责监听端口、接收 TCP 连接、解析 HTTP 报文，再把请求交给应用；FastAPI 是框架，收到后按"方法 + 路径"找到路由函数，在此之前完成 `Depends` 依赖注入和 Pydantic 请求体校验，然后调用你的函数。函数返回的 dict 被 FastAPI 自动序列化为 JSON（默认 200），最后由 Uvicorn 套上 HTTP 响应头发回浏览器。

```
fetch ──HTTP──▶ Uvicorn（收报文/解析）──▶ FastAPI（匹配路由→校验→执行函数）
fetch ◀──HTTP── Uvicorn（发回响应）   ◀── JSON 序列化后的 dict
```

**2. node / npm / node_modules / package.json 在 Python 世界分别对应什么？**

| JS 世界 | Python 世界 |
|---|---|
| node（运行时） | python 解释器（项目钉死 3.12） |
| npm / pnpm（装包、管版本） | uv（现代首选，`uv add` / `uv sync`） |
| node_modules/（项目隔离的依赖目录） | .venv/（虚拟环境，用 `uv run` 自动进入） |
| package.json（元信息 + 依赖清单） | pyproject.toml |

另外 `package-lock.json` 对应 `uv.lock`，锁死精确版本保证别人装出来一样；`npm run dev` 对应 `uv run uvicorn app.main:app --reload`。

**3. Pydantic 模型相比单纯的 TS 类型，多了什么能力？非法请求体时会发生什么？**

TS 类型只在编译期给人/编辑器看，编译后就被擦除，运行时拦不住脏数据；Pydantic 一个模型同时承担"TS interface 描述形状 + Zod 运行时校验"两件事，还能用 `Field(min_length=...)` 表达约束。当参数被声明为 Pydantic 模型时，FastAPI 会拿请求体 JSON 做运行时校验：通过才把可用 `.属性` 访问的对象传进函数；不通过则自动返回 **422** 和逐字段错误（`detail[].loc` 指到出错字段），路由函数根本不会执行。这就是服务端的"零信任边界"——前端页面上的校验可以被绕过，接口必须自己再校验一次。

**4. FastAPI 怎么知道一个参数来自请求体、查询串还是请求头？**

它看参数的**声明方式**，一套固定规则：

- 参数类型是 **Pydantic 模型**（如 `body: EchoIn`）→ 请求体 JSON；
- 参数名与路径里的 `{note_id}` 同名（如 `note_id: int`）→ 路径参数，并自动转换类型；
- 用 `Query(...)` 声明（如 `q: str | None = Query(None)`）→ 查询串；
- 用 `Header(...)` 声明（如 `x_request_id: str | None = Header(default=None)`）→ 请求头，下划线对应 `X-Request-Id`；
- 用 `Depends(...)` 声明 → 依赖注入，由指定函数提供返回值。

**5. 为什么在异步接口里写 `time.sleep` 或用同步 HTTP 客户端会害到所有用户？`await` 期间事件循环在干嘛？**

FastAPI 跑在单线程事件循环上，和 JS 同一模型：线程一次只能执行一段代码。`time.sleep(2)` 或同步 `httpx.get()` 是不"让出"线程的阻塞调用，这 2 秒里事件循环被冻住，无法切换到其他请求，于是全服务所有人一起排队等。而 `await asyncio.sleep(2)` / `await client.get()` 在等待结果期间会把线程**让还给事件循环**，循环趁机去处理别的请求，结果回来后再接着执行——所以调一次要等几秒的 LLM 时，异步能让一个进程同时"挂着"大量等待中的请求。判断方法：需要 `await`、类名常带 `Async`（`AsyncClient`）的才是异步库。

**6. `Depends` 解决什么问题？为什么说它很适合以后做"登录校验"和"数据库连接"？**

`Depends(函数)` 的含义是"调用这个接口前，先帮我执行那个函数，把返回值注入给我"，把每个请求都要做的公共逻辑（取 request_id、鉴权、拿连接）从路由里抽出来复用，类似 React hooks 的组合复用。适合登录校验：可以写 `get_current_user`，没带 token 就在依赖里直接抛 401，路由函数压根不会被执行，鉴权逻辑集中且无法被漏掉。适合数据库连接：连接的建立/释放可以统一在依赖（甚至 lifespan）里管理，路由只声明"我要一个连接"，不关心怎么创建。

**7. 为什么密钥要放环境变量而不是写在代码里？`.env` 和 `.env.example` 的区别？**

数据库地址、API 密钥会随环境（dev/staging/prod）变化，而且是机密；写进代码会进 git 历史，一旦泄露就必须轮换密钥。正确做法是用 pydantic-settings 读环境变量（`APP_` 前缀，如 `APP_LLM_API_KEY`），本地由 `.env` 提供、线上由部署平台注入。`.env` 是含真实值的文件，已在 `.gitignore` 里、绝不提交；`.env.example` 只提交占位模板，让别人知道需要哪些变量。

**8. `response_model` 不配会有什么隐患？**

`response_model` 是出参契约：FastAPI 会据此**过滤**掉模型没声明的字段，并做序列化校验和文档生成。不配置时，函数返回什么字段就原样吐给客户端，将来模型上一旦挂上内部字段（如密码哈希、内部状态），很容易不小心随响应泄露出去；同时 /docs 里也失去准确的响应结构文档。所以即使现在字段简单，也应像 `/echo` 那样显式声明 `response_model=EchoOut`。

**9. `@router.get("/x")` 这个装饰器做了什么？它等价于你熟悉的哪种 JS 写法？**

以 `@` 开头的装饰器贴在函数定义上方，作用是**注册**：把下面的函数登记为"GET /x"这个路径的处理器，请求来时框架就能按方法 + 路径找到它。它等价于 Express 风格的 `router.get('/x', handler)`（或 `app.get('/x', handler)`），只是 JS 把函数当参数传入，Python 用"在函数头上贴标签"的写法完成同一件事。

**10. 全局异常处理器为什么要把错误统一成固定 JSON 形状？**

`@app.exception_handler(AppError)` 会把各处 `raise AppError(code, message, status_code)` 统一转成 `{"error": {"code": ..., "message": ...}}` 这样的稳定结构。前端因此可以可靠地读 `error.code` 做分支处理，而不是用正则去解析一段随时可能变的字符串；监控、网关也能按统一契约识别错误。业务错误信息集中在一处维护，路由里只需表达"出了什么错、用什么状态码"。

---

# 第 2 周 · HTTP/REST 与后端分层 · 自测题参考答案

> 依据 `week2-http-rest-layering.md` 撰写。建议先自己作答再对照。

**1. 画出一个 POST 请求和响应的各个组成部分，并说出创建成功应返回什么状态码、响应体一般放什么。**

```
POST /api/v1/notes?page=1        ← 请求行：方法 + 路径 + 查询串
Authorization: Bearer eyJ...     ← 请求头：鉴权、内容类型、X-Request-Id 等元信息
Content-Type: application/json

{ "title": "学习HTTP", "content": "..." }   ← 请求体：要提交的数据

HTTP/1.1 201 Created            ← 响应行：状态码
Content-Type: application/json

{ "id": 1, "title": "学习HTTP", ... }       ← 响应体
```

创建成功应返回 **201 Created**（不是 200）；响应体一般放**新创建的资源对象**，至少带上服务端生成的 `id`，方便前端后续跳转/查询（项目里 `POST /notes` 就返回 `NoteOut`）。

**2. GET/POST/PUT/PATCH/DELETE 哪些幂等？为什么幂等性对"超时重试"重要？**

幂等指同一请求执行 1 次和 N 次对系统状态的影响相同：GET、PUT、DELETE 幂等，PATCH 基本幂等，**POST 不幂等**（连调两次可能建两条资源）。这对超时重试是命根子——请求超时不代表服务器没收到，客户端/网关可能自动重发、用户也可能连点；幂等方法重发安全，POST 重发则可能造成重复建单、重复扣款。注意 DELETE 的幂等含义是"删第二次时资源已不存在，状态仍是'不存在'，不应报错崩溃"。

**3. 什么时候用 401、403、404、409、422、500？4xx 和 5xx 的本质区别？**

| 状态码 | 使用时机 |
|---|---|
| 401 | 没带凭证/未登录（周 4 的 token） |
| 403 | 登录了但没有权限动这个资源 |
| 404 | 路径对，但 id 对应的资源不存在 |
| 409 | 状态冲突，如标题重复、并发冲突 |
| 422 | 格式能解析但内容不合法（Pydantic 校验失败默认就是它） |
| 500 | 服务端自己崩了的未预期异常，要记日志、别把堆栈吐给用户 |

本质区别：**4xx 是调用方的问题**（改请求即可重试），**5xx 是服务端的问题**（要修服务）。也别把所有错误都返回 200 再在 body 塞 code——监控、重试、网关、缓存都靠状态码判断成败。

**4. 路径参数、查询参数、请求体、请求头各适合放什么信息？各举一例。**

- **路径参数**：资源的身份标识，如 `GET /notes/{note_id}` 里的 `note_id: int`；
- **查询参数**：过滤、分页、搜索这类"筛选条件"，如 `GET /notes?q=HTTP&skip=20&limit=10`；
- **请求体**：要新建/更新的完整数据，如 `POST /notes` 的 `body: NoteIn`（title/content）；
- **请求头**：与业务数据无关的元信息，如 `Authorization: Bearer ...` 鉴权、`X-Request-Id` 链路追踪。

记忆法：路径定位"对谁"，查询串说"怎么筛"，body 装"数据本身"，header 放"元信息"。

**5. 为什么要分层（route/service/data）？如果下周把内存存储换成数据库，哪层会变、哪层不用动？**

全堆在一个路由函数里会把 HTTP 细节、业务规则、数据存取耦死：没法单测业务、没法复用，换存储时一改全乱。三层各管一摊：route 只懂解析参数和转响应，service 只懂业务规则（标题多长、查重、权限），data 层只懂存取。下周接数据库时**只换 data 层**（把内存 `NoteStore` 换成走 SQL 的 repository），route 不动，service 的业务规则也不动——这正是分层的回报。

**6. PATCH 和 PUT 在你写的代码里如何体现？为什么 PATCH 的模型字段都设成可选？**

PUT 是整体替换，客户端必须提供完整新值；PATCH 是局部更新，只给要改的字段。代码里创建用 `NoteIn`（`title` 必填、content 有默认值），PATCH 用 `NotePatch`，其中 `title: str | None = None`、`content: str | None = None` 全部可选。store 的 update 只对"非 None 的字段"执行 `setattr`，所以只传 `{"content": "c2"}` 时 title 保持不变；这里 None 的语义是"这个字段没传、不要动它"，而不是"清空"。

**7. 列表接口为什么必须分页？`total` 有什么用？**

一张表可能有几十万行，不分页一次全取会拖垮数据库内存、网络传输和前端渲染，本质是"结果集无界"；所以列表默认分页并给 limit 设上限（项目里 `limit` 约束 1~100）。`total` 是符合条件的总条数，前端用它和 `skip/limit` 计算总页数、渲染分页器；返回形状由泛型模型 `Page[NoteOut]`（items/total/skip/limit）统一，所有资源复用。

**8. 中间件和你熟悉的 axios 拦截器有什么异同？**

相同点：都是在业务代码**外围统一包一层**，对每一次请求/响应做通用处理（挂 request_id、日志、错误、跨域），业务函数本身无感。不同点：axios 拦截器跑在**浏览器里**，拦截的是前端发出的 HTTP；中间件跑在**服务端**，在请求进入路由前、响应返回后执行（`call_next` 之前/之后），能直接看到 `Request`/`Response`，甚至可以短路直接返回（如鉴权失败直接 401）。项目里的 `RequestLogMiddleware` 就类比一个服务端版的响应拦截器，记录方法、路径、状态码和耗时。

**9. 用自己的话讲 CORS：它在保护谁？为什么用 curl 不受影响？预检请求是什么？为什么 `*` + credentials 危险？**

CORS 背后是**浏览器**的同源策略：a.com 上的脚本默认读不到 b.com 接口的响应，防止恶意网页借你登录态偷取你在别的网站的数据/cookie——它保护的是**浏览器用户**，不是服务器。跨源请求时浏览器先把响应头 `Access-Control-Allow-Origin` 与当前源比对，不放行就拦下响应并报 CORS 错误；curl/Postman/服务端没有"同源策略"这回事，当然不受限制，所以 CORS 不是鉴权。带自定义头或某些方法时，浏览器会先发一个 `OPTIONS` **预检请求**问服务器"我能不能这样调"，框架自动应答。`allow_origins=["*"]` 配合 `allow_credentials=True` 等于允许**任意网站**带着用户的 cookie/凭证调你的接口，直接架空同源策略的保护目的，生产必须精确列真实域名。

**10. 为什么密钥/隐私不能写进日志和代码？**

写进代码会进 git 历史，任何能看到仓库的人都能拿到，泄露后只能轮换密钥；日志同样是数据泄露面——它可能被多人查看、被平台采集、长期留存，所以也不能打印 API key、完整身份证等敏感信息。密钥走环境变量（`.env` 不进 git），日志只记"发生了什么 + 关键 id + 结果"并做脱敏，再用日志级别区分严重程度。

---

# 第 3 周 · 关系数据库与 SQL · 自测题参考答案

> 依据 `week3-sql-postgres.md` 与项目 `sql/week3/` 建表脚本撰写。建议先自己作答再对照。

**1. 表、行、列、主键、外键分别是什么？用 users/documents 的一对多举例说明外键存在哪张表。**

- **表**：一类实体的结构定义（列名 + 类型 + 约束），相当于 TS interface；
- **行（row）**：一条具体记录，相当于数组里的一个对象；
- **列（column）**：一个字段，如 `email`、`title`；
- **主键（PRIMARY KEY）**：每行的唯一身份证，项目里是自增 `id`；
- **外键（FOREIGN KEY）**：一行指向另一张表某行的引用。

一个用户拥有多个文档、一个文档只属于一个用户，所以外键放在"多"的一方：`documents.owner_id INTEGER NOT NULL` 引用 `users.id`（`FOREIGN KEY (owner_id) REFERENCES users(id) ON DELETE CASCADE`），而不是在 users 里存文档数组。

**2. 为什么关系数据库要"拆表"，而不是在用户对象里存文档数组？什么是规范化，解决什么问题？**

在用户行里塞文档数组/JSON 会带来冗余和不一致：作者改名要更新每篇文档里冗余的作者信息，漏一处就自相矛盾；拆表后改名只改 `users` 一行。独立的 documents 表还能单独对文档做约束、索引、分页和查询。这就是**规范化（normalization）**的直觉——"每件事实只存一处"，关系靠外键表达，需要时用 JOIN 拼回来。数据库是长期保存、被并发访问的唯一事实来源，和前端"为当前渲染临时冗余"的数据结构正好相反。

**3. 写出：插入、按条件查询、更新、删除各一条 SQL，并说明 WHERE 的重要性。**

以项目 `documents` 表（列：title/content/owner_id/created_at）为准：

```sql
INSERT INTO documents (title, content, owner_id)
VALUES ('新文档', '正文内容', 1);

SELECT id, title FROM documents
WHERE owner_id = 1 ORDER BY id DESC LIMIT 10;

UPDATE documents SET title = '改名后的标题' WHERE id = 1;

DELETE FROM documents WHERE id = 2;
```

`WHERE` 决定语句作用于**哪些行**；`UPDATE`/`DELETE` 不写 WHERE 会作用于全表，是真实事故来源。好习惯：先用同样条件 `SELECT` 一遍确认范围，再执行改/删。

**4. INNER JOIN 和 LEFT JOIN 的区别？"统计每个用户文档数，没有文档的显示 0"为什么必须用 LEFT JOIN？`COUNT(d.id)` 和 `COUNT(*)` 在这题结果有何不同？**

INNER JOIN 只返回两边都匹配得上的行；LEFT JOIN 以左表为准，右表没匹配时左表行也保留，对应列补 NULL。以 users 为左表统计时，赵六（0 篇）在 documents 里没有匹配，INNER JOIN 会直接丢掉他，只有 LEFT JOIN 能保住这一行并显示 0：

```sql
SELECT u.id, u.name, COUNT(d.id) AS doc_count
FROM users u
LEFT JOIN documents d ON d.owner_id = u.id
GROUP BY u.id, u.name;
```

必须数 `COUNT(d.id)`：它只数非 NULL 值，赵六那行 `d.id` 是 NULL，所以数出 0；而 `COUNT(*)` 数的是 JOIN 后的行数，赵六也有一行补 NULL 的结果行，会被错误数成 1。

**5. WHERE 和 HAVING 的执行时机区别？**

`WHERE` 在 GROUP BY **之前**对原始行逐行过滤，不能对聚合结果过滤；`HAVING` 在分组**之后**对"整组"过滤，所以条件里可以写聚合函数。例如先 `WHERE` 掉不相关的文档行，再 GROUP BY 按用户分组，最后用 `HAVING COUNT(d.id) > 1` 只留文档数大于 1 的用户。顺序记忆：FROM/JOIN → WHERE → GROUP BY → HAVING → ORDER BY/LIMIT。

**6. 索引为什么让查询变快？它的两个代价是什么？什么列适合/不适合建索引？怎么用工具验证它是否生效？**

没索引时 `WHERE owner_id = 1` 要逐行全表扫描，一百万行看一百万次；索引是数据库额外维护的有序数据结构（通常是 B 树，可二分查找），像书后的"关键词→页码"，直接定位。两个代价：①占额外磁盘；②每次 INSERT/UPDATE/DELETE 都要同步维护索引，写入变慢。适合建在高频出现在 `WHERE`/`JOIN`/`ORDER BY` 且区分度高的列（如外键 `owner_id`、创建时间，项目里有 `idx_documents_owner`）；性别这种只有几个值、区分度低的列和小表没必要建。用执行计划验证：SQLite 是 `EXPLAIN QUERY PLAN SELECT ...`（建前看到 `SCAN documents`，建后变成 `SEARCH ... USING INDEX`），Postgres 用 `EXPLAIN ANALYZE`，性能问题靠 EXPLAIN 说话而不是猜。

**7. LIMIT/OFFSET 分页怎么写？为什么深分页慢？keyset 分页的思路？**

`LIMIT n OFFSET m` 表示跳过 m 条取 n 条：第 1 页 `LIMIT 20 OFFSET 0`，第 2 页 `LIMIT 20 OFFSET 20`。深分页（如 `OFFSET 100000`）慢，是因为数据库仍要先计算并跳过前面的 10 万行，越翻越慢。keyset 分页改为"记住上一页最后一条的游标"：`WHERE id < :last_id ORDER BY id DESC LIMIT 20`，直接从索引位置往后取，不再跳过海量行（本周知道思路即可）。

**8. 事务解决什么问题？BEGIN/COMMIT/ROLLBACK 各做什么？用"转账"或"建文档+写日志"解释原子性。**

事务保证一组写操作"要么全成，要么全败"，不会留下半成品。`BEGIN` 开始事务；`COMMIT` 把这一组修改一起正式提交，COMMIT 后即使断电也不丢（持久性）；中途任何一条出错执行 `ROLLBACK`，整组撤销，数据库回到 BEGIN 之前。项目的例子是给赵六建文档同时往 `audit_log` 写一条 `doc_created`——不能出现"文档建了、日志没写"；换成转账就是"A 扣钱、B 加钱"两条语句，任何一条失败都回滚，钱不会凭空消失或多出。这就是 ACID 里的原子性，另外还有一致性（约束始终成立）、隔离性（并发互不干扰）。

**9. SQLite 和 Postgres 最主要的区别是什么？为什么生产用 Postgres？**

SQLite 是**嵌入式**的：整个库就是一个 `.db` 文件，没有独立服务进程，零安装，适合学习和本地；而且它默认不开外键约束，每个连接都要先 `PRAGMA foreign_keys = ON`。PostgreSQL 是真正的**客户端-服务器**数据库（独立进程监听 5432），默认强制外键（但不会自动给外键列建索引，需手动 `CREATE INDEX`），支持高并发、更丰富严格的类型（`BIGSERIAL`/`VARCHAR(n)`/`TIMESTAMPTZ`/`JSONB`）和扩展（以后装 pgvector 做向量检索），`EXPLAIN ANALYZE` 输出也更详细。生产要面对多人并发、严格类型和生态扩展，所以选 Postgres；两者 SQL 九成通用，JOIN、GROUP BY、索引、事务的写法完全一样。

**10. 为什么说数据库是系统的"唯一事实来源"，这要求你对写数据抱什么态度？**

前端的数据结构服务于"当前这次界面渲染"，可以临时、冗余、刷新就丢；数据库里的数据要长期保存、被所有请求并发共享，一旦写错就是**永久**的，并会污染所有依赖它的界面和服务。因此写数据要严肃：靠 NOT NULL/UNIQUE/外键等约束在数据库侧把脏数据挡在门外，该原子的多步操作放进事务，改删前先 SELECT 同条件确认范围、绝不忘写 WHERE，让不合格的写入根本进不来。
