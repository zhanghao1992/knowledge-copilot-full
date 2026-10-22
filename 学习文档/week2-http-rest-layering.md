# 第 2 周 · HTTP/REST 与后端分层

> 你做前端时天天调接口，但可能没系统地从"服务端这一侧"理解过：方法、状态码、REST 资源、幂等、参数到底从哪来、为什么要分层、CORS 到底在防什么。
> 本周把这些补齐，并在项目里用**内存数据**（先用一个 Python list 假装数据库）实现一套完整的"资源增删改查"。数据库是下周的事，本周只关注 HTTP 与代码组织。
> 交付物：一组规范的 REST 接口（内存版 notes 资源）：列表/详情/创建/更新/删除，正确使用方法与状态码、统一响应与错误、参数校验、CORS、结构化日志。

---

## 1. 本周目标

- [ ] 吃透一次 HTTP 请求/响应的组成：方法、路径、查询串、请求头、状态码、响应体
- [ ] 理解 REST：把一切抽象成"资源"，用方法表达动作；理解幂等
- [ ] 掌握四种参数来源：路径参数、查询参数、请求体、请求头；各自该放什么
- [ ] 学会后端**分层**：route（HTTP）→ service（业务）→ 内存"数据层"，为什么不能全写在路由里
- [ ] 统一响应/错误规范，用对状态码（200/201/204/400/404/409/422）
- [ ] 分页：offset/limit 与返回总数；为什么不能一次返回全部
- [ ] 配置不同环境、结构化日志、请求日志中间件、CORS 从原理到配置
- [ ] 用内存 list 实现 notes CRUD 并写测试（不碰数据库）

---

## 2. 概念对照（前端视角）

| 你熟悉的 | 后端对应概念 |
|---|---|
| `fetch(url, {method, body, headers})` | 后端读取这四样并决定返回什么——你现在站在被调用的那一端 |
| 只关心接口给我的 JSON | 你要**设计**这个 JSON 的形状、状态码、错误格式 |
| 前端 axios 拦截器 | 后端"中间件 / 依赖 / 异常处理器"：在业务前后统一处理 |
| React 组件里直接 fetch | 后端要**分层**：HTTP 处理 / 业务规则 / 数据存取分开 |
| 路由库（react-router） | 服务端路由：方法 + 路径 → 处理函数 |
| 前端遇到报错看 console | 后端要写**日志**：请求日志、错误日志，线上排障全靠它 |
| 开发时 CORS 报错就开个代理 | 本周从原理上搞懂 CORS 到底在保护谁 |

---

## 3. 核心知识（从零讲）

### 3.1 一次 HTTP 请求长什么样

请求：
```
POST /api/v1/notes?page=1      ← 方法 + 路径 + 查询串
Host: 127.0.0.1:8000
Authorization: Bearer eyJ...   ← 请求头（元信息：鉴权、内容类型）
Content-Type: application/json
X-Request-Id: abc-123

{ "title": "学习HTTP", "content": "..." }   ← 请求体（数据本身）
```
响应：
```
HTTP/1.1 201 Created           ← 状态码
Content-Type: application/json
X-Request-Id: abc-123

{ "id": 1, "title": "学习HTTP", "content": "..." }
```
- **方法（method）**表达"想干什么"；**路径**表达"对谁干"；**查询串**放过滤/分页参数；**请求体**放要提交的数据；**请求头**放元信息（鉴权、内容类型、追踪 id）。
- 后端要在响应里给出：**正确的状态码 + 稳定形状的 JSON + 必要的响应头**。

四种参数在 FastAPI 里：
```python
@router.get("/notes/{note_id}")
async def get_note(
    note_id: int,                       # 路径参数，自动转 int
    q: str | None = Query(None),        # 查询参数 /notes/{id}?q=xx
    # body: NoteIn                     # Pydantic 模型 → 请求体（POST 里演示）
    x_request_id: str | None = Header(None),  # 请求头
):
    ...
```

### 3.2 HTTP 方法与状态码（后端必须用对）

方法语义（REST 约定）：
| 方法 | 含义 | 是否幂等 |
|---|---|---|
| GET | 读取，**不应修改任何数据** | 是（调多次结果一样） |
| POST | 新建（也用于非标准动作） | 否（调两次可能建两条） |
| PUT | 整体替换（客户端提供完整新值） | 是 |
| PATCH | 局部更新（只给要改的字段） | 基本是 |
| DELETE | 删除 | 是（删第二次仍"不存在"，不应报错崩） |

> **幂等**：同一个请求执行一次和执行 N 次，对系统状态的影响相同。这点对网络重试极其重要——请求可能因超时被客户端重发，GET/PUT/DELETE 安全，POST 重复可能造成重复扣款/重复建单。

常用状态码（这次要能自己选对）：
| 码 | 含义 | 什么时候用 |
|---|---|---|
| 200 OK | 成功 | GET、PATCH、PUT 成功 |
| 201 Created | 已创建 | POST 新建成功，通常返回新对象 |
| 204 No Content | 成功但无返回体 | DELETE 成功 |
| 400 Bad Request | 请求本身有误 | 通用错误（能用更精确的码就用更精确的） |
| 401 Unauthorized | 未登录/没凭证 | 没带 token（周 4） |
| 403 Forbidden | 登录了但没权限 | 登录了但不能动这个资源（周 4） |
| 404 Not Found | 资源不存在 | id 查不到 |
| 409 Conflict | 状态冲突 | 如唯一标题重复、并发冲突 |
| 422 Unprocessable Entity | 格式对但内容不合法 | FastAPI/Pydantic 校验失败默认用它 |
| 500 Internal Server Error | 服务端自己崩了 | 未预期异常；要记日志，别把堆栈吐给用户 |

> 经验：**4xx 是调用方的问题（可改请求重试），5xx 是你的问题（要修服务）**。别把所有错误都返回 200 然后在 body 里塞 `code`——HTTP 状态码本身就是给程序读的契约（监控、重试、缓存都依赖它）。

### 3.3 REST：把业务抽象成"资源"

不要设计成：
```
/getAllNotes      /createNote      /deleteNote?id=1    # 把动作写进路径（RPC 风格）
```
REST 风格用"名词 + 方法"：
```
GET    /api/v1/notes          # 列表（可带 ?q=&skip=&limit=）
POST   /api/v1/notes          # 新建
GET    /api/v1/notes/{id}     # 详情
PATCH  /api/v1/notes/{id}     # 局部更新
DELETE /api/v1/notes/{id}     # 删除
```
- 路径里是**资源名词复数**（notes），动作交给 HTTP 方法。
- 资源之间的从属：`GET /users/{id}/notes`（某用户的笔记）——周 4 有了用户后会用到。
- REST 不是宗教，复杂操作（如"审批通过""触发重新生成 embedding"）也可以用 `POST /notes/{id}/publish` 这种"动作子路径"。先把标准 CRUD 做规范。

### 3.4 后端分层：route → service → data

新手最容易犯的错：把校验、业务规则、数据存取、HTTP 细节全堆在一个路由函数里。后果是没法测试、没法复用、一改全乱。

分成三层（本周 data 层先用内存）：
```
routes/notes.py   只懂 HTTP：解析参数、调 service、把结果/错误转成响应
services/note.py  只懂业务规则：标题能多长、谁能改、查重——不碰 Request/Response
repositories/    （周 4 接数据库；本周用内存存储）只懂存取
```

```python
# app/services/note_store.py（内存"数据库"，进程重启数据消失——正好说明为什么下周需要真数据库）
from dataclasses import dataclass, field

@dataclass
class Note:
    id: int
    title: str
    content: str = ""

class NoteStore:
    def __init__(self) -> None:
        self._items: list[Note] = []
        self._seq = 0

    def list(self, skip: int, limit: int) -> tuple[list[Note], int]:
        return self._items[skip:skip + limit], len(self._items)

    def get(self, note_id: int) -> Note | None:
        return next((n for n in self._items if n.id == note_id), None)

    def create(self, title: str, content: str) -> Note:
        if any(n.title == title for n in self._items):
            raise ValueError("duplicate_title")
        self._seq += 1
        note = Note(id=self._seq, title=title, content=content)
        self._items.append(note)
        return note

    def update(self, note_id: int, **fields) -> Note | None:
        note = self.get(note_id)
        if note is None:
            return None
        for k, v in fields.items():
            if v is not None:
                setattr(note, k, v)
        return note

    def delete(self, note_id: int) -> bool:
        note = self.get(note_id)
        if note is None:
            return False
        self._items.remove(note)
        return True

store = NoteStore()   # 单例（教学用；重启即丢，周 4 换成数据库）
```

```python
# app/api/routes/notes.py
from fastapi import APIRouter, Depends, Query, status
from app.core.errors import AppError
from app.schemas import NoteIn, NotePatch, NoteOut, Page
from app.services import note_store

router = APIRouter(prefix="/notes", tags=["notes"])

@router.get("", response_model=Page[NoteOut])
async def list_notes(skip: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100)):
    items, total = note_store.store.list(skip, limit)
    return {"items": items, "total": total, "skip": skip, "limit": limit}

@router.post("", response_model=NoteOut, status_code=status.HTTP_201_CREATED)
async def create_note(body: NoteIn):
    try:
        return note_store.store.create(body.title, body.content)
    except ValueError as e:
        if str(e) == "duplicate_title":
            raise AppError("note_title_exists", "标题已存在", 409)
        raise

@router.get("/{note_id}", response_model=NoteOut)
async def get_note(note_id: int):
    note = note_store.store.get(note_id)
    if note is None:
        raise AppError("note_not_found", "笔记不存在", 404)
    return note

@router.patch("/{note_id}", response_model=NoteOut)
async def patch_note(note_id: int, body: NotePatch):
    note = note_store.store.update(note_id, title=body.title, content=body.content)
    if note is None:
        raise AppError("note_not_found", "笔记不存在", 404)
    return note

@router.delete("/{note_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_note(note_id: int) -> None:
    if not note_store.store.delete(note_id):
        raise AppError("note_not_found", "笔记不存在", 404)
```

为什么这样分：
- 路由函数里**没有业务规则**（查重规则在 store/service），以后接数据库只换数据层，路由不动。
- 数据校验（长度、类型）交给 Pydantic；**业务校验**（标题重复、权限）放 service，用 `AppError` 表达。
- `Page[NoteOut]` 用泛型分页模型，所有资源复用（下例）。

分页 schema：
```python
from pydantic import BaseModel
from typing import Generic, TypeVar
T = TypeVar("T")
class Page(BaseModel, Generic[T]):
    items: list[T]
    total: int
    skip: int
    limit: int
```
> 为什么分页：一个表可能有几十万行，全量返回会拖垮网络和内存。列表接口默认就要能分页；`total` 让前端算总页数。深分页（skip 很大）的性能问题是数据库话题，周 3/4 讲。

### 3.5 请求体校验：创建 vs 局部更新

```python
class NoteIn(BaseModel):                       # 创建：字段必填
    title: str = Field(min_length=1, max_length=100)
    content: str = Field(default="", max_length=5000)

class NotePatch(BaseModel):                    # PATCH：所有字段可选
    title: str | None = Field(default=None, min_length=1, max_length=100)
    content: str | None = Field(default=None, max_length=5000)
```
- POST 用 `NoteIn`（必须给全必填项）；PATCH 用 `NotePatch`（只传要改的字段，None 表示"不改"）。
- 这是 PUT 与 PATCH 区别的落地：整体替换 vs 局部更新。

### 3.6 日志：后端的"黑匣子"

前端出错用户能看到界面；后端跑在机房，**线上 99% 的排障靠日志**。Python 标准库 `logging` 就够用（或用 loguru/structlog，周 11 再升级结构化日志）。

```python
import logging
logger = logging.getLogger("copilot")

# 在每个关键动作记录：发生了什么、关键 id、结果（不要记密钥/完整身份证等敏感信息）
logger.info("note_created", extra={"note_id": note.id})
logger.error("create_note_failed: %s", exc)
```

加一个简单的**请求日志中间件**（记录每个请求的方法、路径、耗时、状态码、request_id）：
```python
import time, logging
from starlette.middleware.base import BaseHTTPMiddleware

class RequestLogMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        start = time.perf_counter()
        response = await call_next(request)
        dur_ms = (time.perf_counter() - start) * 1000
        logging.getLogger("copilot").info(
            "%s %s -> %s %.1fms",
            request.method, request.url.path, response.status_code, dur_ms,
        )
        return response

# main.py: app.add_middleware(RequestLogMiddleware)
```
- **中间件**：在请求进入路由前、响应返回后统一处理的层（类比前端 axios 拦截器，但是在服务端）。日志、CORS、压缩、鉴权都常放这里。
- request_id 贯穿日志：把第 1 周的 `X-Request-Id` 写进每条日志，一次请求的所有日志能串起来（周 11 接 tracing 的雏形）。

### 3.7 CORS：浏览器的"同源策略"，不是服务端安全措施

你在前端一定遇到过 CORS 报错。理解它在保护谁：
- **同源策略是浏览器实施的安全限制**：你的网页脚本（在 a.com）默认不能用 JS 读取 b.com 接口的响应（防止恶意网站偷取你在别的网站的数据/cookie）。
- 跨源时浏览器先发请求，再检查响应头 `Access-Control-Allow-Origin` 是否允许当前源；不允许就把响应拦下来并报 CORS 错误。
- **注意**：这只约束**浏览器里的 JS**。用 curl/Postman/服务端调接口完全不受限。所以 CORS 不是真正的访问控制，真正的保护要靠鉴权（周 4）。

开发时前后端不同端口（前端 5173、后端 8000）属于跨源，需要后端明确允许：
```python
from fastapi.middleware.cors import CORSMiddleware

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],   # 生产换成你的真实域名，不要用 ["*"] 配合凭证
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
```
- 简单请求直接带 CORS 头；带自定义头/某些方法会先发一个 `OPTIONS` **预检请求**问服务器"我能不能这么调"，框架自动处理。
- 规则：**开发可宽松，生产精确到域名**；`allow_origins=["*"]` 与 `allow_credentials=True` 不能同时用于放行任意源。

### 3.8 环境配置分层

dev（本地）/ staging（预发）/ prod（生产）用不同配置，靠环境变量切换（第 1 周的 settings）。代码不随环境变化，变化的只有环境变量。本周先理解：数据库地址、CORS 域名、日志级别、是否开调试都应来自配置，不写死。

---

## 4. 练习清单（在 knowledge-copilot 真做，全部内存存储）

- [ ] 新建 `app/services/note_store.py`（上面的内存版）和 notes 的 Pydantic schemas
- [ ] 实现完整 5 个接口：`GET/POST /notes`、`GET/PATCH/DELETE /notes/{id}`
- [ ] 状态码用对：创建返回 201、删除返回 204、查无返回 404、重复标题返回 409、校验失败 422
- [ ] 列表加分页（skip/limit + total），用 Swagger/curl 验证各种边界（limit 超过 100 被 422 拦）
- [ ] PATCH 只改传了的字段：只传 `content` 时 title 不变
- [ ] 加请求日志中间件，调几个接口确认终端打印方法/路径/状态/耗时
- [ ] 配置 CORS 允许 `http://localhost:5173`；可选起一个 vite hello-world 从浏览器 fetch 验证，再故意改成不允许的源看浏览器报错
- [ ] 为 notes 写测试：创建→详情→列表→更新→删除的完整 happy path，以及 404/409/422 三类错误
- [ ] 把 `environment` 放进 `/health` 返回，确认读的是 `.env`
- [ ] 写 `WEEK2-NOTES.md`：记录"状态码选择"和"CORS 原理"你自己的理解

测试示例：
```python
def test_note_crud_flow(client):
    r = client.post("/api/v1/notes", json={"title": "t1", "content": "c1"})
    assert r.status_code == 201
    nid = r.json()["id"]
    assert client.get(f"/api/v1/notes/{nid}").json()["title"] == "t1"
    assert client.patch(f"/api/v1/notes/{nid}", json={"content": "c2"}).json()["content"] == "c2"
    assert client.delete(f"/api/v1/notes/{nid}").status_code == 204
    assert client.get(f"/api/v1/notes/{nid}").status_code == 404

def test_duplicate_title_conflict(client):
    client.post("/api/v1/notes", json={"title": "same"})
    r = client.post("/api/v1/notes", json={"title": "same"})
    assert r.status_code == 409
```

---

## 5. 常见坑（规则 + 原因）

1. **GET 接口里修改数据**——违反 HTTP 语义，预取/爬虫/刷新会意外触发删改。原因：GET 被默认可安全重试和缓存。只把 GET 用于读取。
2. **所有错误都返回 200 + body code**——监控、重试、网关、缓存全失效。原因：基础设施靠状态码判断成败。用对 4xx/5xx，业务错误码放 body。
3. **POST 不做幂等防护导致重复创建**——网络重试/用户连点会建多条。原因：POST 天然非幂等。可用唯一约束（周 4）或幂等键，前端按钮防连点只是第一层。
4. **业务逻辑、SQL（以后）、Request 对象全堆路由里**——无法单测、无法复用。原因：把 HTTP 细节和业务规则耦合了。坚持 route→service→data 分层。
5. **列表不分页一次返回全部**——数据量大时内存/网络爆掉。原因：结果集无界。默认分页并设 limit 上限。
6. **PATCH 把没传的字段当成"清空"**——用"传了才更新"，区分 None（不改）和显式置空。原因：PATCH 是局部更新语义。
7. **生产环境 `allow_origins=["*"]` 又带凭证**——等于向任意网站敞开带 cookie 的访问。原因：违背同源策略保护目的。生产精确列域名。
8. **把 CORS 当鉴权**——curl 直接绕过。原因：CORS 只是浏览器约束。真正防护靠周 4 的认证授权。
9. **日志打印密钥、完整用户隐私**——日志可能被多人/平台看到。原因：日志是数据泄露面。脱敏，且用日志级别区分。
10. **内存存储当持久化**——重启数据全没。本周是刻意为之，下周换数据库；别把这种单例 list 用到真实项目。

---

## 6. 自测题（能讲清再进第 3 周）

1. 画出一个 POST 请求和响应的各个组成部分，并说出创建成功应返回什么状态码、响应体一般放什么。
2. GET/POST/PUT/PATCH/DELETE 哪些幂等？为什么幂等性对"超时重试"重要？
3. 什么时候用 401、403、404、409、422、500？4xx 和 5xx 的本质区别？
4. 路径参数、查询参数、请求体、请求头各适合放什么信息？各举一例。
5. 为什么要分层（route/service/data）？如果下周把内存存储换成数据库，哪层会变、哪层不用动？
6. PATCH 和 PUT 在你写的代码里如何体现？为什么 PATCH 的模型字段都设成可选？
7. 列表接口为什么必须分页？`total` 有什么用？
8. 中间件和你熟悉的 axios 拦截器有什么异同？
9. 用自己的话讲 CORS：它在保护谁？为什么用 curl 不受影响？预检请求是什么？为什么 `*` + credentials 危险？
10. 为什么密钥/隐私不能写进日志和代码？

---

## 7. 拓展阅读（不阻塞主线）

- MDN：HTTP 概述 / HTTP 状态码 / CORS（讲得最清楚）
- REST 论文与 RESTful API 设计指南（理解资源与幂等即可，不必教条）
- FastAPI 文档：Path/Query/Body 参数、中间件、CORS
- 幂等性（idempotency）与"幂等键"模式（支付类系统核心，了解）
- 状态码决策图（如 "httpstatuses.com" 一类速查）

> 下一周：[week3-sql-postgres.md](./week3-sql-postgres.md) —— 你写的内存 list 一重启就没，下周让数据真正"活下来"：关系数据库与 SQL 从零学起。
