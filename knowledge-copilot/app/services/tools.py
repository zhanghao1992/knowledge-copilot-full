"""第 8 周工具层：工具的「说明书」、参数零信任校验与白名单执行。

分层位置：services 层，被 tool_loop.py 调用；工具内部再调 crud（关系库）与
rag_service（检索），但工具本身不懂 HTTP、也不懂 LLM 的消息协议。

关键设计「为什么」：
1. 模型**不会执行函数**，它只产出「想调某个名字 + 一段 JSON 参数」的意图；真正执行
   发生在我们的进程里。所以 name 必须过白名单、参数必须过 Pydantic 校验，
   和第 1 周 HTTP 入参、第 5 周结构化输出是同一条「不可信输入」规则。
2. 用户身份只从 ToolContext（服务端 JWT 解析出的 user）注入，工具参数模型里
   **根本没有 user_id 字段**。模型哪怕被文档里的注入文本诱导「用管理员身份查」，
   也无处传参——权限靠架构保证，不靠模型自觉。
3. 工具出参统一是精简 JSON 字符串，异常也转成 `{"error": ...}` 而不是抛 500：
   工具失败应当是模型能读、能自我修正的信息，而不是让用户看到服务端报错。
4. schema 与可执行函数放在同一张注册表里，避免「说明书说有这个工具、代码却没有」或
   两边参数不同步的漂移（前端类比：路由表与组件放在一处，而不是维护两份清单）。
"""

from __future__ import annotations

import ast
import json
import operator
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app import crud
from app.models import User
from app.services.embedding import get_embedding_client
from app.services.rag_service import hybrid_retrieve


@dataclass(frozen=True)
class ToolContext:
    """工具执行时的服务端上下文：只有服务端能给的东西才放这里。

    db：当前请求的数据库会话（属主隔离由 crud 的 *_for_user 保证）；
    user：JWT 解析出的当前用户。二者都**不由模型参数提供**，防止提示注入提权。
    """

    db: AsyncSession
    user: User


# ---- 参数模型：既是 Pydantic 校验器，也是给模型看的 JSON Schema -----------------


class CalculatorIn(BaseModel):
    """精确四则运算入参。只收表达式字符串，不收任意 Python 代码。"""

    expression: str = Field(
        min_length=1,
        max_length=100,
        description="只含数字与 + - * / 的算式，例如 '234*567'；不要写文字或变量名",
    )


class WeatherIn(BaseModel):
    """模拟天气查询入参（本周没有真实天气 API，重点是工具选择机制）。"""

    city: str = Field(min_length=1, max_length=30, description="中文城市名，例如：北京、长春")
    unit: Literal["celsius", "fahrenheit"] = Field(
        default="celsius", description="温度单位；用户没指定时用 celsius"
    )


class ListDocumentsIn(BaseModel):
    """列出「我的文档」入参：身份由服务端注入，所以这里没有 owner_id。"""

    limit: int = Field(default=5, ge=1, le=20, description="最多返回几篇，1~20")


class GetDocumentIn(BaseModel):
    """按 id 读取我的一篇文档详情。"""

    doc_id: int = Field(ge=1, description="文档 id，从 list_my_documents 的结果里取")


class SearchKBIn(BaseModel):
    """私有知识库检索入参。让模型自己决定「要不要查」，而不是每问必查。"""

    query: str = Field(min_length=1, max_length=300, description="要在私有文档里检索的问题或关键词")
    top_k: int = Field(default=4, ge=1, le=10, description="返回几条片段，1~10")


ToolFunc = Callable[[BaseModel, ToolContext], Awaitable[str]]


# ---- 工具实现：全部返回精简 JSON 字符串 -----------------------------------------

_ALLOWED_BINOPS: dict[type[ast.operator], Callable[[float, float], float]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}


def _eval_arithmetic(node: ast.AST) -> float:
    """用 AST 白名单求值，绝不用 eval。

    为什么：模型给的表达式是不可信输入，`eval` 能执行任意代码（读文件、发请求）。
    这里只允许数字字面量、一元负号与四则运算，其它节点一律 ValueError。
    """

    if isinstance(node, ast.Expression):
        return _eval_arithmetic(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        if isinstance(node.value, bool):  # bool 是 int 的子类，别把它当数字
            raise ValueError("不支持布尔值")
        return float(node.value)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_eval_arithmetic(node.operand)
    if isinstance(node, ast.BinOp) and type(node.op) in _ALLOWED_BINOPS:
        left, right = _eval_arithmetic(node.left), _eval_arithmetic(node.right)
        return _ALLOWED_BINOPS[type(node.op)](left, right)
    raise ValueError("只支持数字与 + - * / 四则运算")


async def calculator(args: BaseModel, _ctx: ToolContext) -> str:
    """精确计算：234×567 这类题交给 Python 算，别信模型的算术。"""

    expression = CalculatorIn.model_validate(args).expression
    value = _eval_arithmetic(ast.parse(expression, mode="eval"))
    return json.dumps({"expression": expression, "result": value}, ensure_ascii=False)


async def get_weather(args: BaseModel, _ctx: ToolContext) -> str:
    """查询城市天气（模拟数据）。

    本周不接真实第三方 API：用城市名哈希出确定性结果，测试可断言、离线可跑。
    真实接入时要加超时、状态码处理，并校验目标地址防 SSRF（见 week8 课程 3.5）。
    """

    a = WeatherIn.model_validate(args)
    temp_c = sum(ord(ch) for ch in a.city) % 15 + 18  # 确定性「假温度」，仅用于演示
    temp = temp_c if a.unit == "celsius" else round(temp_c * 9 / 5 + 32, 1)
    unit = "°C" if a.unit == "celsius" else "°F"
    return json.dumps(
        {"city": a.city, "temp": temp, "unit": unit, "condition": "晴", "source": "mock"},
        ensure_ascii=False,
    )


async def list_my_documents(args: BaseModel, ctx: ToolContext) -> str:
    """列出当前登录用户的文档；owner_id 只取 ctx.user.id。"""

    a = ListDocumentsIn.model_validate(args)
    items, total = await crud.document.list_for_user(ctx.db, ctx.user.id, 0, a.limit)
    return json.dumps(
        {
            "total": total,
            "items": [{"id": d.id, "title": d.title, "status": d.status} for d in items],
        },
        ensure_ascii=False,
    )


async def get_document(args: BaseModel, ctx: ToolContext) -> str:
    """读取我的一篇文档详情；越权与不存在返回同一个 not_found（不泄露存在性）。"""

    a = GetDocumentIn.model_validate(args)
    doc = await crud.document.get_for_user(ctx.db, a.doc_id, ctx.user.id)
    if doc is None:
        return json.dumps({"error": "not_found", "doc_id": a.doc_id}, ensure_ascii=False)
    # 工具返回要精简：正文截到 2000 字，别把整坨文本塞回 messages 烧 token
    return json.dumps(
        {"id": doc.id, "title": doc.title, "content": doc.content[:2000]},
        ensure_ascii=False,
    )


async def search_knowledge_base(args: BaseModel, ctx: ToolContext) -> str:
    """把 W6/W7 的混合检索包装成模型可自主调用的工具。

    与 /rag/ask 的区别：这里只做检索（不调 LLM 生成答案），结果回灌后由
    工具循环里的模型自己组织语言；owner_id 依旧由 ctx 注入，检索层强制隔离。
    """

    a = SearchKBIn.model_validate(args)
    q_embedding = await get_embedding_client().aembed_query(a.query)
    hits = hybrid_retrieve(a.query, ctx.user.id, q_embedding)[: a.top_k]
    return json.dumps(
        {
            "count": len(hits),
            "hits": [
                {
                    "doc_id": h.doc_id,
                    "section": h.section,
                    "snippet": (h.parent_text or h.text)[:300],
                    "rrf_score": round(h.rrf_score, 5),
                }
                for h in hits
            ],
        },
        ensure_ascii=False,
    )


ToolSpec = tuple[type[BaseModel], str, ToolFunc]

# 白名单：name -> (参数模型, 说明书, 真实函数)。三件事放一起，避免漂移。
# description 要写清「何时用 / 何时别用」，模型靠它判断意图；写得笼统就会乱调。
TOOL_REGISTRY: dict[str, ToolSpec] = {
    "calculator": (
        CalculatorIn,
        "精确计算四则算式。用户问算术、乘除、百分比换算时调用；"
        "不要用于需要外部事实或查资料的问题。",
        calculator,
    ),
    "get_weather": (
        WeatherIn,
        "查询指定城市的当前天气。用户问天气、气温时调用；"
        "问历史天气或内部资料时不要用（本工具返回的是模拟数据）。",
        get_weather,
    ),
    "list_my_documents": (
        ListDocumentsIn,
        "列出当前用户自己的文档（id/标题/状态）。用户问「我有哪些文档」或"
        "需要先知道 id 才能读详情时调用；不要用于检索文档正文内容。",
        list_my_documents,
    ),
    "get_document": (
        GetDocumentIn,
        "按 id 读取当前用户的一篇文档正文。先用 list_my_documents 拿到 id 再调用；"
        "id 必须是列表里出现过的，不能猜。",
        get_document,
    ),
    "search_knowledge_base": (
        SearchKBIn,
        "在用户自己的私有文档里做语义+关键词混合检索，返回相关片段。"
        "涉及公司制度、内部手册、已上传资料时调用；寒暄、通用编程知识、"
        "实时天气和算术题**不要**调用。",
        search_knowledge_base,
    ),
}


def build_tool_specs() -> list[dict]:
    """生成 OpenAI 兼容的 tools 参数（每项的 parameters 由 Pydantic 自动产出）。

    返回形如 [{"type": "function", "function": {name, description, parameters}}]。
    model_json_schema() 复用第 1/5 周同一个 Pydantic：字段的 description、
    ge/le、Literal 枚举都会变成给模型看的约束，模型乱传参数时也能被校验拦住。
    """

    return [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": description,
                "parameters": schema.model_json_schema(),
            },
        }
        for name, (schema, description, _func) in TOOL_REGISTRY.items()
    ]


async def execute_tool(name: str, arguments_json: str, ctx: ToolContext) -> tuple[str, bool]:
    """按白名单执行一个工具调用，返回 (结果 JSON 字符串, 是否成功)。

    所有失败（未知工具 / JSON 解析失败 / 参数校验失败 / 工具内部异常）都转成
    `{"error": ...}` 回灌给模型，让模型有机会换参数重试或如实说明，绝不抛成 500。
    返回值里的 bool 只用于生成前端可观测的 steps 记录，不参与协议。
    """

    def _err(kind: str, detail: str) -> tuple[str, bool]:
        return json.dumps({"error": kind, "detail": detail}, ensure_ascii=False), False

    entry = TOOL_REGISTRY.get(name)
    if entry is None:
        return _err("unknown_tool", f"未注册的工具：{name}")
    schema, _description, func = entry

    try:
        raw = json.loads(arguments_json or "{}")
    except json.JSONDecodeError as exc:
        return _err("invalid_json", str(exc))
    try:
        # 零信任：模型给的 JSON 与 HTTP 请求体同级，必须过 Pydantic 才能进内部函数
        args = schema.model_validate(raw)
    except ValidationError as exc:
        return _err("invalid_args", exc.errors(include_url=False)[0]["msg"])

    try:
        result = await func(args, ctx)
    except Exception as exc:  # 工具内部异常不能炸穿整个请求
        return _err("tool_failed", f"{type(exc).__name__}: {exc}")
    return result, True
