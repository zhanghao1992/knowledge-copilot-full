# 第 1 周 · Python + FastAPI 起步（写给前端工程师）

> 你有 JS/TS 经验，没做过服务端。本周目标：**把 Python 语言和工程写法用 JS 心智理解透**，并用 FastAPI 跑起一个真正的 HTTP 接口。
> 项目骨架已经在 `../knowledge-copilot/` 跑通，本周是**边读它的代码边理解**，不要求你从零默写。
> 交付物：能独立解释骨架每一行；自己加一个接口；理解"什么是 Web 框架、什么是接口、服务是怎么跑起来的"。

---

## 1. 本周目标

- [ ] 理解"后端服务"到底是什么：一个一直运行、等 HTTP 请求并返回响应的程序
- [ ] 掌握 Python 相对 JS 的关键语法差异（缩进、类型注解、字典/列表、None、async）
- [ ] 理解 uv / 虚拟环境 / 包（对应 node/npm/node_modules）
- [ ] 跑起 `knowledge-copilot`，会用热重载、看 Swagger、curl 调接口
- [ ] 看懂 FastAPI 的路由、Pydantic 校验、`Depends`、启动生命周期、统一错误处理
- [ ] 自己动手加一个带校验的新接口并写测试
- [ ] 建立"同步会阻塞、异步不阻塞"的直觉（周 5 调 LLM 的命根子）

---

## 2. 概念对照表（先看这张表，再读代码）

### 2.1 语言与工具链

| JS / 前端 | Python | 说明 |
|---|---|---|
| node 运行时 | python 解释器 | 执行代码的程序 |
| npm / pnpm / bun | **uv**（现代首选） | 装包、管版本、锁依赖 |
| package.json | pyproject.toml | 项目元信息 + 依赖清单 |
| package-lock.json | uv.lock | 锁定精确版本，保证别人装出来一样 |
| node_modules/ | .venv/（虚拟环境） | 依赖装在项目隔离目录里 |
| `npm run dev` | `uv run uvicorn ... --reload` | 启动开发服务器（热重载） |
| `.env` + dotenv | `.env` + pydantic-settings | 读环境变量配置 |
| TypeScript 类型注解 | Python 类型注解 | 写法不同，见下 |
| ESLint + Prettier | **ruff**（一个工具同时干这两件事） | lint + format |
| Jest / Vitest | **pytest** | 测试框架 |

### 2.2 语法对照（最常用的 20 个）

| JS/TS | Python | 备注 |
|---|---|---|
| `const x = 1` | `x = 1` | 无声明关键字；常量靠约定大写 `MAX=10` |
| `let` / 重新赋值 | 直接 `x = 2` | — |
| `null` | `None` | — |
| `undefined`（没有独立对应） | 取值前字段不存在会抛错 | Python 不区分 null/undefined |
| `true / false` | `True / False` | 首字母大写 |
| `&&` `||` `!` | `and` `or` `not` | 单词关键字 |
| `===` / `!==` | `==` / `!=`（Python 里正常用） | Python 的 `==` 不会乱转类型 |
| 字符串 `"a"` / 模板串 `` `a${x}` `` | `"a"` / `f"a{x}"` | f-string 插值 |
| 数组 `[1,2]` | 列表 `[1, 2]` | 可变、有序 |
| 对象 `{a: 1}` | 字典 `{"a": 1}` 或 `dict(a=1)` | 键常用字符串 |
| `arr.map(x => x*2)` | `[x*2 for x in arr]` | **列表推导式**，Python 高频 |
| `arr.filter(x => x>0)` | `[x for x in arr if x > 0]` | — |
| `Object.entries(obj)` | `d.items()` | 遍历键值 |
| `arr.length` | `len(arr)` | 内置函数，不是属性 |
| 函数 `function f(a){}` / `(a)=>{}` | `def f(a):` | 缩进当花括号 |
| 箭头函数返回表达式 | `lambda a: a*2` | 匿名函数 |
| 解构 `const {a} = obj` | `a = obj["a"]`（或 dataclass 属性） | — |
| `import x from 'm'` | `from m import x` | — |
| `export` | 顶层定义即可被 import | 没有 export 关键字 |
| `async/await` + Promise | `async def` + `await` + 协程 | 语法几乎一样，机制见 §3.5 |
| `try/catch/throw` | `try/except/raise` | — |
| 可选链 `a?.b` | `a.b if a else None`（3.10 前） | 现代版见类型注解里的 `| None` |

### 2.3 三个必须适应的"硬差异"

1. **缩进即语法**：没有 `{}`，同一层级用 4 个空格表示属于同一个块。缩进错了程序直接报错或逻辑变了。
2. **类型注解默认只是提示，不强制**：`def f(x: int)` 传字符串运行时不会自动报错——**直到 FastAPI/Pydantic 在边界上用它做运行时校验**（这正是它俩的价值，也是周 5 约束 LLM 输出的关键）。
3. **一切靠"环境"**：Python 项目要先激活/使用对应虚拟环境，否则装包、运行会串到全局。用 uv 时统一写 `uv run xxx`，它会自动用项目的 `.venv`，不用手动激活。

---

## 3. 核心知识（从零讲）

### 3.1 后端服务到底是什么（前端最该先建立的画面）

你写前端时，代码跑在用户浏览器里。后端则相反：**一段一直运行在某台机器上的程序，监听一个端口（如 8000），等别人通过网络发 HTTP 请求进来，处理后返回响应。**

```
浏览器 / 你的 fetch  ──HTTP 请求──▶  后端程序（uvicorn 跑着 FastAPI）
                                  │  1. 收到请求：方法、路径、头、请求体
                                  │  2. 按"路径 + 方法"找到你写的处理函数
                                  │  3. 执行业务逻辑（这周只是返回写死的数据）
浏览器 / 你的 fetch  ◀──HTTP 响应──┘  4. 返回状态码 + 响应体（通常是 JSON）
```

- **Uvicorn** 是"服务器"（server）：负责真正监听端口、收发 HTTP，类比你用 `vite dev` 时底层那个 Node 进程，但它跑的是生产可用的 ASGI 服务器。
- **FastAPI** 是"框架"：帮你把 URL 路径映射到 Python 函数、解析请求、校验数据、自动生成文档。你只写"某个路径被请求时执行什么"。
- 关系类似：**Uvicorn 是运行环境，FastAPI 是你基于它写应用的库**（就像浏览器跑你的 React，React 帮你组织 UI）。

ASGI 是 Python 的异步 Web 标准（了解名词即可），它让一个进程能高效挂起大量"正在等待"的请求——周 5 调很慢的 LLM 时你会感谢这个设计。

### 3.2 uv 与项目结构（对着骨架看）

骨架目录（已存在）：
```
knowledge-copilot/
  pyproject.toml        # 依赖清单（看 package.json）
  uv.lock               # 锁定版本（看 package-lock.json）
  .python-version       # 钉死 Python 3.12
  .env.example          # 环境变量模板
  app/                  # 你的应用代码
    __init__.py         # 把 app 标记为一个"包"（空文件即可）
    main.py             # 入口：创建 FastAPI 实例、注册路由
    schemas.py          # Pydantic 数据模型（看 TS 的 interface + Zod）
    core/
      config.py         # 读环境变量
      errors.py         # 统一错误类
    api/
      deps.py           # 可复用依赖（Depends）
      routes/
        health.py       # GET /health
        echo.py         # POST /echo
  tests/                # pytest 测试
```

> `__init__.py` 是什么：Python 用它识别"这个文件夹是一个可以被 import 的包"。新版 Python 支持隐式包，但项目里显式放一个空文件最稳、工具识别最好。

常用命令（在项目根目录）：
```bash
uv sync                       # 按 uv.lock 装齐依赖（看 npm ci）
uv add httpx                  # 加一个运行依赖（看 npm install xxx）
uv add --dev ruff             # 加开发依赖
uv run uvicorn app.main:app --reload   # 起服务；app.main:app = "app/main.py 里的 app 变量"
uv run pytest                 # 跑测试
uv run ruff check .           # lint
uv run ruff format .          # 格式化
```

### 3.3 第一个接口：路由函数长什么样

打开 `app/api/routes/health.py`：
```python
from fastapi import APIRouter, Depends
from app.api.deps import get_request_id

router = APIRouter(tags=["health"])     # 建一个"路由分组"，像 Express 的 Router()

@router.get("/health")                   # 装饰器：声明"GET /health 由下面函数处理"
async def health_check(request_id: str = Depends(get_request_id)) -> dict[str, str]:
    return {"status": "ok", "request_id": request_id}
```

逐行理解：
- `APIRouter(tags=[...])`：一组路由的集合。最后在 `main.py` 用 `app.include_router(router, prefix="/api/v1")` 挂上去，于是真实路径是 `/api/v1/health`。
- `@router.get("/health")` 是**装饰器**（decorator）：以 `@` 开头，作用是"注册"——把下面的函数登记为这个路径的处理器。可类比 JS 里 `router.get('/health', handler)`，只是 Python 用"贴标签"的写法。
- `async def health_check(...)`：处理函数。**函数返回的 dict 会被 FastAPI 自动序列化成 JSON**，默认状态码 200。
- 返回类型注解 `-> dict[str, str]` 写给人和工具看（IDE 提示、文档）。

在 `main.py` 里：
```python
app = FastAPI(title="knowledge-copilot", version="0.1.0", lifespan=lifespan)
app.include_router(health.router, prefix="/api/v1")
```
这就是"创建应用 + 把路由分组挂到 /api/v1 前缀下"。

### 3.4 Pydantic：请求进来的"Zod + TS 类型"二合一

前端你可能这样校验：先用 TS interface 描述形状，再用 Zod 在运行时校验。Python 这边**一个 Pydantic 模型同时干这两件事**。

`app/schemas.py`：
```python
from pydantic import BaseModel, ConfigDict, Field

class EchoIn(BaseModel):
    model_config = ConfigDict(extra="ignore")          # 多传的字段直接忽略
    message: str = Field(min_length=1, max_length=1000)
    times: int = Field(default=1, ge=1, le=10)

class EchoOut(BaseModel):
    reply: str
    request_id: str
```

- `class EchoIn(BaseModel)`：定义一个数据模型。`message: str` 是类型注解；`Field(...)` 加约束（最小长度、数值范围）。
- 当路由写成 `async def echo(body: EchoIn)`，FastAPI 看到参数类型是个 Pydantic 模型，就会：
  1. 取 HTTP 请求体（JSON）；
  2. **按模型做运行时校验**；
  3. 通过→给你一个能用 `body.message` 访问的对象；不通过→**自动返回 422 和详细错误**，你的函数根本不会执行。
- 这就是"零信任边界"：**前端可以绕过你页面上的校验直接调接口，所以服务端必须再校验一次**。Pydantic 帮你做。

`echo.py` 里：
```python
@router.post("/echo", response_model=EchoOut)
async def echo(body: EchoIn, request_id: str = Depends(get_request_id)) -> EchoOut:
    return EchoOut(reply=body.message * body.times, request_id=request_id)
```
- 参数 `body: EchoIn` → 来自请求体。
- `response_model=EchoOut` → 声明出参形状，FastAPI 据此过滤/校验/生成文档，**避免不小心把内部字段（比如以后的密码哈希）返回出去**。
- Python 里字符串乘整数表示重复：`"ab" * 3 == "ababab"`（小彩蛋，演示用）。

**怎么区分参数来自哪？**（FastAPI 的核心规则）
- 参数类型是 **Pydantic 模型** → 请求体 JSON。
- 出现在**路径里** `{id}` 且函数有同名参数 `id: int` → 路径参数，还会自动转类型。
- 用 `Query(...)` / `Header(...)` 声明 → 查询串 / 请求头。
- 用 `Depends(...)` → 依赖注入（见 §3.6）。

### 3.5 async/await 与"别阻塞事件循环"（本周最重要的内功）

JS 和 Python 的异步模型惊人地像，因为都是**单线程事件循环**：

- 你在 JS 里 `await fetch(...)` 时，线程并不会卡死等结果，而是去干别的，等响应回来再接着执行。
- Python 的 `async def` + `await` 一模一样：`await` 一个慢操作（网络、数据库、LLM）时，事件循环可以去处理别的请求。

但有一个致命陷阱：
```python
import time, httpx, asyncio

async def bad():
    time.sleep(2)          # ❌ 同步阻塞：这 2 秒整个服务"冻住"，所有其他请求排队
    r = httpx.get(url)     # ❌ 同步 HTTP 客户端，同样卡死事件循环

async def good():
    await asyncio.sleep(2)                     # ✅ 异步，让出线程
    async with httpx.AsyncClient() as c:       # ✅ 异步 HTTP 客户端
        r = await c.get(url)
```
**规则：在 `async def` 里，所有慢操作都必须用"异步版本"并 `await`。**
- 为什么周 5 重要：调用 LLM 一次要等几秒，全服务可能同时有很多人在等。用异步客户端，一个进程能同时"挂着"成百上千个等待中的请求；用同步库，则一个人等模型时所有人都卡。
- 怎么判断一个库是不是异步：函数需要 `await`、类名常带 `Async`（`AsyncOpenAI`、`AsyncSession`、`AsyncClient`）。

> 现在先记住结论。周 1 的练习会让你亲手制造一次阻塞，看到两个请求互相卡住。

### 3.6 Depends：FastAPI 的"可复用逻辑注入"

看 `app/api/deps.py`：
```python
import uuid
from fastapi import Header

def get_request_id(x_request_id: str | None = Header(default=None)) -> str:
    return x_request_id or str(uuid.uuid4())
```
然后路由参数里写 `request_id: str = Depends(get_request_id)`。

含义：**"调用这个接口前，先帮我执行 `get_request_id`，把它的返回值传给我。"**
- 类比：像 React hooks 的"组合复用"，或一个在每次请求前自动运行、能拿到请求数据的函数。
- 用途很大：周 4 会写 `get_current_user = Depends(...)` 做登录校验（没带 token 直接 401，进不了路由）；还会注入数据库连接。
- `x_request_id: str | None = Header(default=None)`：从请求头 `X-Request-Id` 取值，没有就是 None。`str | None` 是"字符串或空"的类型写法（对应 TS 的 `string | null`）。

### 3.7 配置与密钥：为什么用环境变量

`app/core/config.py`：
```python
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="APP_", extra="ignore")
    environment: str = "dev"
    database_url: str = "sqlite+aiosqlite:///./dev.db"
    llm_api_key: str = ""

settings = Settings()
```
- 代码里**绝不写死**数据库地址、API 密钥这些（会随环境变化、是机密）。它们放在**环境变量**里，本地用 `.env` 文件提供，线上由部署平台注入。
- `env_prefix="APP_"` 表示读名为 `APP_DATABASE_URL` 的变量映射到 `database_url`。
- `.env` 已在 `.gitignore`，**密钥绝不进 git**；提交的是 `.env.example`（只有占位）。
- 代码里用 `settings.llm_api_key` 访问。这是后端第一天就要养成的习惯（前端很少接触密钥，后端天天接触）。

### 3.8 统一错误处理与启动生命周期

错误（`app/core/errors.py` + `main.py`）：
```python
class AppError(Exception):
    def __init__(self, code, message, status_code=400): ...

@app.exception_handler(AppError)
async def app_error_handler(_, exc: AppError):
    return JSONResponse(status_code=exc.status_code,
                        content={"error": {"code": exc.code, "message": exc.message}})
```
- 后端约定：**错误也要返回结构化、稳定的 JSON 形状**，前端才能可靠地读 `error.code` 分支处理，而不是解析一段字符串。
- 以后任何地方 `raise AppError("doc_not_found", "文档不存在", 404)`，都会被统一转成规范响应。

生命周期（`main.py` 的 `lifespan`）：
```python
@asynccontextmanager
async def lifespan(app):
    # 服务启动时执行一次：以后这里放"连接数据库""初始化模型"
    yield
    # 服务关闭时执行：释放连接
```
类比：React 里 `useEffect` 的"挂载时 / 卸载时"，但作用于整个服务进程。

### 3.9 Swagger：白送的接口文档 + 调试台

启动后访问 `http://127.0.0.1:8000/docs`：
- FastAPI 根据你的路由和 Pydantic 模型**自动生成**交互式 API 文档（OpenAPI 标准）。
- 能直接在网页上填参数、点 "Execute" 发请求。周 4 配了登录后还能用 Authorize 按钮带 token。
- 这就是为什么要认真写类型注解和 `Field(description=...)`：**它们同时是文档**。

---

## 4. 练习清单（在 knowledge-copilot 真做）

先把骨架跑起来（已装过依赖，直接起）：
```bash
cd ~/Documents/my_code/python-learn/ai全栈/knowledge-copilot
uv run uvicorn app.main:app --reload
```

- [ ] 打开 `http://127.0.0.1:8000/docs`，点 Execute 调通 `/health` 和 `/echo`
- [ ] 用终端 curl 调一次（注意 `-N` 以后流式会用）：
      `curl localhost:8000/api/v1/health`
- [ ] 给 `/echo` 发非法 JSON（空 message、times=999），在 Swagger 和 curl 里观察 **422** 的返回，读懂 `detail[].loc` 指到了哪个字段
- [ ] 在 `app/api/routes/` 新建 `ping.py`：`GET /api/v1/ping?name=张三` 返回 `{"pong": "你好，张三"}`
      （提示：用 `name: str = Query(...)`，并在 main.py include_router）
- [ ] 给 ping 加一个 Pydantic 出参模型 `PingOut`，用 `response_model`
- [ ] 在某个接口里故意写 `time.sleep(2)`（同步阻塞），同时开两个终端请求，观察它们被串行卡住；
      改成 `await asyncio.sleep(2)` 再试，体会事件循环。**验证完务必改回来。**
- [ ] 在 `.env` 里加 `APP_ENVIRONMENT=local`，在接口里返回 `settings.environment`，确认环境变量被读到
- [ ] 在 `tests/` 里给你的 ping 接口写 2 个测试（正常 + 缺 name 参数时的 422），跑 `uv run pytest`
- [ ] 跑 `uv run ruff check .` 和 `uv run ruff format .`，让代码保持干净
- [ ] 把今天的真机踩坑写进项目根的 `WEEK1-NOTES.md`

写测试长这样（参考已有 `tests/test_echo.py`）：
```python
def test_ping_ok(client):
    r = client.get("/api/v1/ping", params={"name": "张三"})
    assert r.status_code == 200
    assert r.json()["pong"] == "你好，张三"
```

---

## 5. 常见坑（规则 + 原因）

1. **在 `async def` 里用同步慢调用（`requests`、`time.sleep`、同步 DB 驱动）**——会冻结整个事件循环，所有用户的请求一起等。原因：单线程在那个调用上被占住，无法切换。用 `Async*` 版本 + `await`。
2. **不用 `uv run` 直接敲 python/uvicorn**——可能用到全局环境，报"模块找不到"。原因：没进项目虚拟环境。统一 `uv run`，或先 `source .venv/bin/activate.fish`。
3. **混用空格/Tab 或缩进层级错**——`IndentationError`。原因：Python 缩进就是语法。在编辑器开"显示空白字符"，统一 4 空格（ruff format 会修）。
4. **忘了 `await` 一个协程**——拿到一个没执行的协程对象，逻辑不生效。原因：`async` 函数只有被 await/调度才真正运行。看到 `<coroutine object>` 就是漏 await。
5. **可变默认参数** `def f(items=[])`——这个列表在多次调用间共享，会累积。原因：默认值在函数定义时只创建一次。写成 `items: list | None = None`，函数内 `items = items or []`。
6. **以为类型注解会自动校验**——普通函数注解不拦运行时；只有 FastAPI/Pydantic 在入口处才强制。原因：Python 类型默认是"建议"。
7. **3.14 上装某些 AI/数据库库失败**——预编译轮子还没出。本项目已 pin 3.12，别动 `.python-version`。
8. **改了代码没生效**——确认是用 `--reload` 起的；新增文件有时需要重启。`__init__.py` 缺失也会导致 import 失败。
9. **把 `.env` 提交进 git**——泄露密钥。原因：机密一旦进入 git 历史就要轮换。`.gitignore` 已排除，只提交 `.env.example`。

---

## 6. 自测题（能讲清再进第 2 周）

1. 用你自己的话描述：从浏览器发出请求，到收到 JSON，中间 Uvicorn 和 FastAPI 各做了什么？
2. node / npm / node_modules / package.json 在 Python 世界分别对应什么？
3. Pydantic 模型相比单纯的 TS 类型，多了什么能力？非法请求体时会发生什么？
4. FastAPI 怎么知道一个参数来自请求体、查询串还是请求头？
5. 为什么在异步接口里写 `time.sleep` 或用同步 HTTP 客户端会害到所有用户？`await` 期间事件循环在干嘛？
6. `Depends` 解决什么问题？为什么说它很适合以后做"登录校验"和"数据库连接"？
7. 为什么密钥要放环境变量而不是写在代码里？`.env` 和 `.env.example` 的区别？
8. `response_model` 不配会有什么隐患？
9. `@router.get("/x")` 这个装饰器做了什么？它等价于你熟悉的哪种 JS 写法？
10. 全局异常处理器为什么要把错误统一成固定 JSON 形状？

---

## 7. 拓展阅读（不阻塞主线，按需）

- FastAPI 官方教程（写得极好，当手册查，不用通读）：https://fastapi.tiangolo.com/tutorial/
- Pydantic v2 文档（AI 栈地基，值得细读模型部分）：https://docs.pydantic.dev/latest/
- uv 文档：https://docs.astral.sh/uv/
- Python 官方教程（补列表推导、字典、装饰器、生成器等语言细节）：https://docs.python.org/3/tutorial/
- ASGI 概念（知道名词即可）：https://asgi.readthedocs.io/

> 下一周：[week2-http-rest-layering.md](./week2-http-rest-layering.md) —— 把"后端在做什么"系统化：HTTP 方法/状态码、REST、分层、查询参数、CORS、日志，前端调了多年接口，这次从服务端这一侧看懂它。
