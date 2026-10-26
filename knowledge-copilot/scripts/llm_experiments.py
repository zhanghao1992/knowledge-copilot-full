"""第 5 周真实 LLM 实验脚本（需要真实 DeepSeek key，打真实网络、花真实费用）。

四个子实验分别对应第 5 周的知识点：
1. first       —— 第一次调通 LLM：看完整返回结构、finish_reason、usage，
                  并按价目表算一次请求多少钱（建立「token=计费单位」直觉）。
2. errors      —— 错误分类：错 key→401（不重试）、超时→可重试、超长输入→400（不重试）。
                  对应 week5「哪些错误该重试、哪些重试只会再错一次」。
3. temperature —— temperature=0 vs 1 同一问题各跑 5 次，用「去重后不同回答数」
                  直观感受随机性：temperature=0 也不保证逐字相同（后端有批处理采样）。
4. tokens      —— 本地 tiktoken 估算 vs API 真实 usage 中英文对照，
                  理解「为什么中文比英文费 token」，以及计费只能信 usage。

用法（在项目根目录 knowledge-copilot/；务必带 UV_CACHE_DIR，见 WEEK4-NOTES 缓存权限坑）：

    export UV_CACHE_DIR="$PWD/.uv-cache"
    # 先在 .env 填好 APP_LLM_API_KEY（以及可选的 APP_LLM_BASE_URL / APP_LLM_MODEL），然后：
    uv run python scripts/llm_experiments.py all          # 跑全部实验
    uv run python scripts/llm_experiments.py first        # 第一条请求 + 打印完整返回/usage + 算钱
    uv run python scripts/llm_experiments.py errors       # 错key 401 / 短超时 / 超长输入超窗
    uv run python scripts/llm_experiments.py temperature  # temperature=0 vs 1 各 5 次稳定性
    uv run python scripts/llm_experiments.py tokens       # tiktoken 估算 vs 真实 usage 对照
    # 若提示 ModuleNotFoundError: app，前面加 PYTHONPATH=.：
    PYTHONPATH=. uv run python scripts/llm_experiments.py first

怎样算实验通过（不是「不报错」就算过，要看到对应现象）：
- first：打印出 choices / usage，成本是一个几分钱量级的小数；
- errors：三个异常类型分别带 401 / 超时 / 400 特征，脚本身不崩；
- temperature：temperature=0 的回答去重数明显少于 =1；
- tokens：真实 prompt_tokens 与本地估算有偏差，中文偏差更大。

说明：
- 脚本独立直连 AsyncOpenAI，不复用 Web 服务，方便单独观察原始返回与异常。
- 价格单位：人民币元 / 1K token。DeepSeek 定价以官方价目表为准，
  这里给出占位常量，跑前按 https://api-docs.deepseek.com/ 最新价更新。
- 所有结果只打印，不写库。
"""

from __future__ import annotations

import asyncio
import sys

from openai import AsyncOpenAI

from app.core.config import settings
from app.services.llm import estimate_tokens

# DeepSeek 价目（元 / 1K token）——按官方最新价目表修改这两个常量。
# deepseek-chat 历史价（缓存未命中输入 / 输出），仅用于课堂成本估算演示。
PRICE_INPUT_PER_1K = 0.002  # 占位：输入每 1K token 的人民币价格（请核对官方价）
PRICE_OUTPUT_PER_1K = 0.008  # 占位：输出每 1K token 的人民币价格（输出更贵）


def _client(timeout: float = 30.0, api_key: str | None = None) -> AsyncOpenAI:
    """构造一个 OpenAI 兼容客户端（DeepSeek 接口与 OpenAI 同构，只换 base_url/key）。

    timeout：单次请求超时秒数，实验 2b 会故意传 0.001 制造超时；
    api_key：显式传 key（错 key 实验用），不传则读 .env 里的 APP_LLM_API_KEY。
    """
    return AsyncOpenAI(
        # 最后的 "missing-api-key" 只是占位，保证没配 key 时错误信息也能看懂
        api_key=api_key or settings.llm_api_key or "missing-api-key",
        base_url=settings.llm_base_url,
        timeout=timeout,
    )


def _cost(prompt_tokens: int, completion_tokens: int) -> float:
    """按「输入/输出分别计价」估算人民币费用。

    真实计费就是这条公式：输入输出单价不同（输出更贵），
    各自 token 数 / 1000 再乘每 1K 单价后相加。
    """
    return (
        prompt_tokens / 1000 * PRICE_INPUT_PER_1K
        + completion_tokens / 1000 * PRICE_OUTPUT_PER_1K
    )


async def exp_first_call() -> None:
    """第一条请求：打印完整返回、finish_reason、usage，并对照价目表算钱。"""

    print("\n=== 实验 1：第一条请求 / 读 finish_reason & usage / 算成本 ===")
    client = _client()
    resp = await client.chat.completions.create(
        model=settings.llm_model,
        messages=[
            {"role": "system", "content": "你是一个简洁的技术助手，用中文回答。"},
            {"role": "user", "content": "用一句话解释什么是 RAG。"},
        ],
        temperature=0.3,
    )
    # model_dump_json：把 Pydantic 响应对象完整展开，先亲眼看清返回结构再谈封装
    print("完整返回对象：", resp.model_dump_json(indent=2, exclude_none=True))
    choice = resp.choices[0]
    usage = resp.usage
    # finish_reason=stop 表示正常答完；length 表示被 max_tokens 截断（内容没说完）
    print("finish_reason =", choice.finish_reason)
    print("回答 =", choice.message.content)
    print(
        f"usage: prompt={usage.prompt_tokens}, completion={usage.completion_tokens}, "
        f"total={usage.total_tokens}"
    )
    cost = _cost(usage.prompt_tokens, usage.completion_tokens)
    print(f"本次估算成本 ≈ ¥{cost:.6f}（输入 {PRICE_INPUT_PER_1K}、输出 "
          f"{PRICE_OUTPUT_PER_1K} 元/1K token）")


async def exp_errors() -> None:
    """错误实验：错 key(401)、短 timeout(超时)、超长输入(超窗 400)。

    重点观察：401/400 立即返回且不应重试；超时可重试。
    """

    print("\n=== 实验 2：错误分类（错key / 短超时 / 超长输入）===")

    # 2a. 错 key：应抛 AuthenticationError（HTTP 401）
    # 错误分类的工程意义：服务层要按类型决定「重试 / 直接报错 / 提示用户」，
    # 不能对所有异常无脑重试——401、400 重试 100 次还是失败，只会放大故障。
    # 2a. 错 key：应抛 AuthenticationError（HTTP 401）
    print("\n-- 2a. 错误 key --")
    bad = _client(api_key="sk-invalid-xxxxxxxxxxxxxxxx")
    try:
        await bad.chat.completions.create(
            model=settings.llm_model,
            messages=[{"role": "user", "content": "hi"}],
        )
        print("意外：错 key 竟然成功了")
    except Exception as exc:  # noqa: BLE001 实验脚本就是要看原始异常类型
        print(f"异常类型: {type(exc).__name__}")
        print(f"status_code: {getattr(exc, 'status_code', None)}")
        print("=> 服务层应映射为 llm_unauthorized(401)，且不重试")

    # 2b. 极短超时：应抛 APITimeoutError
    print("\n-- 2b. timeout=0.001s --")
    fast = _client(timeout=0.001)
    try:
        await fast.chat.completions.create(
            model=settings.llm_model,
            messages=[{"role": "user", "content": "写一篇 500 字作文"}],
        )
        print("意外：超短超时竟然成功了")
    except Exception as exc:  # noqa: BLE001
        print(f"异常类型: {type(exc).__name__}")
        print("=> 服务层应映射为 llm_unavailable(504)，属于可重试错误")

    # 2c. 超长输入触发超窗：构造约 30 万字符，应被 400 拒绝（BadRequestError）。
    # 300_000 是 Python 的数字下划线写法，等价 300000，纯为可读性。
    print("\n-- 2c. 超长输入超窗 --")
    huge = "测" * 300_000
    client = _client()
    try:
        await client.chat.completions.create(
            model=settings.llm_model,
            messages=[{"role": "user", "content": huge}],
        )
        print("意外：超长输入竟然成功了（可能该模型窗口很大，可调大字符数）")
    except Exception as exc:  # noqa: BLE001
        print(f"异常类型: {type(exc).__name__}")
        print(f"status_code: {getattr(exc, 'status_code', None)}")
        print("=> 服务层应映射为 llm_bad_request(400)，400 不重试")


async def exp_temperature() -> None:
    """temperature=0 vs 1，同一 prompt 各跑 5 次，看稳定性差异。"""

    print("\n=== 实验 3：temperature 稳定性（各 5 次）===")
    # 选一个有很多种合理答法的短问题，才看得出发散；问「1+1=?」区别会很小
    prompt = "用 10 个字以内形容大海。"
    client = _client()
    # 单变量对照：只有 temperature 不同，prompt/模型/其它参数全部固定
    for temp in (0, 1):
        print(f"\n-- temperature={temp} --")
        answers: list[str] = []
        for i in range(5):  # 同参数重复 5 次，用 set 去重量化「稳不稳」
            resp = await client.chat.completions.create(
                model=settings.llm_model,
                messages=[{"role": "user", "content": prompt}],
                temperature=temp,
            )
            ans = resp.choices[0].message.content or ""
            answers.append(ans)
            print(f"  {i + 1}. {ans}")
        uniq = len(set(answers))
        print(f"  去重后不同回答数: {uniq}/5")
    print("结论：temperature=0 也不保证 5 次逐字相同；temperature=1 发散明显更多。")


async def exp_tokens() -> None:
    """tiktoken(cl100k_base) 估算 vs API 真实 usage 对照（中英文各一段）。"""

    print("\n=== 实验 4：本地估算 token vs 真实 usage ===")
    client = _client()
    # 两段字数相近的中英文：用来观察「中文一个字往往占 1 个以上 token」
    samples = {
        "英文": "Retrieval-Augmented Generation combines retrieval with generation.",
        "中文": "检索增强生成把外部知识检索和大模型生成结合在一起。",
    }
    for label, text in samples.items():
        # 本地用 tiktoken 的 cl100k_base 词表估算（服务层 estimate_tokens 同款）
        est = estimate_tokens(text)
        resp = await client.chat.completions.create(
            model=settings.llm_model,
            messages=[{"role": "user", "content": text}],
            temperature=0,
            max_tokens=16,  # 只关心输入 token，把回答截短，省钱且更快
        )
        # usage.prompt_tokens 是服务商按自家分词器算出的真实计费输入量
        real_prompt = resp.usage.prompt_tokens
        print(f"[{label}] 字数={len(text)}  tiktoken估算={est}  真实prompt_tokens={real_prompt}")
    print("结论：cl100k_base 与 DeepSeek 分词器有偏差，仅用于本地预估；计费永远以 usage 为准。")


async def main() -> None:
    """命令行入口：按第 1 个参数选择跑哪个子实验，默认 all。"""
    if not settings.llm_api_key:
        print("警告：未在 .env 设置 APP_LLM_API_KEY，真实调用实验会失败（401）。")
        print("除 errors 里的『错 key』实验外，请先填 key 再跑。\n")

    # sys.argv[1]：终端里跟在脚本名后的第一个词，如 ... llm_experiments.py errors
    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    # 分发表：名字 -> 实验协程函数。比一串 if/elif 更容易增删子实验。
    table = {
        "first": exp_first_call,
        "errors": exp_errors,
        "temperature": exp_temperature,
        "tokens": exp_tokens,
    }
    if which == "all":
        # dict 按插入顺序遍历，保证四个实验按 1→4 的教学顺序执行
        for fn in table.values():
            await fn()
    elif which in table:
        await table[which]()
    else:
        # 不认识的子命令：打印文件头用法说明并以非 0 退出码失败
        print(__doc__)
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
