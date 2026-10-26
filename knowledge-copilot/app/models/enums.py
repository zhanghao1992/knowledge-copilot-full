"""跨表共享的枚举类型。

DocumentStatus 同时受两层约束（第 6 周）：
- Python 层：mapped_column 的类型是 Enum，写错状态在代码里就过不了类型检查；
- 数据库层：native_enum=False 会落成 VARCHAR + CHECK，绕过 ORM 直接写库也拦得住。
存库用小写值（values_callable），而不是枚举成员名 PROCESSING。
"""

import enum


class DocumentStatus(enum.StrEnum):
    """文档的 RAG 索引状态机：processing → ready / failed。

    StrEnum：成员本身就是小写字符串（str(成员)==成员值），JSON 序列化/比较都自然，
    语义上等价于 TS 的联合字面量类型 "processing" | "ready" | "failed"。
    """

    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"
