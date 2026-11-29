# 第 12 周 · Langfuse 云观测接入（第一组已交付）

> 本轮只做 Langfuse 云接入，不动 pgvector 真库、不碰用量表。
> **凭据全程未落盘**：本轮没拿到云免费档 key，所以用本地 mock OTLP 端点
> 完成真实 SDK 的端到端验证；真云连通冒烟待 key 到手后补。
> 默认后端仍是 `noop`，不配置就零上报、零外部依赖影响。

## 一、交付内容

| 文件 | 作用 |
|---|---|
| `app/observability/langfuse_tracer.py` | `LangfuseTracer`：W11 `Span` → Langfuse observation 适配器 |
| `app/observability/tracing.py` / `__init__.py` | `configure_tracer("langfuse")` 注册云后端；新增 `shutdown_tracer()` |
| `app/core/config.py` | `langfuse_host` / 三个凭据 / `langfuse_sample_rate` |
| `app/main.py` | lifespan 退出时 `shutdown_tracer()` 冲刷缓冲 |
| `tests/test_langfuse_tracer.py` | 13 个离线单测（假 client，零网络零密钥） |
| `tests/test_tracing.py` | +1 条 token 计数脱敏回归 |
| `scripts/week12_langfuse_smoke.py` | 本地 mock OTLP / 真云两种冒烟模式 |
| `.env.example` / 后端 README / WEEK11-NOTES | 配置说明、进度与债务同步 |
| `pyproject.toml` / `uv.lock` | `langfuse 5.2.0` |
| `scripts/ci-local.sh` | 去掉 `rm -rf .pytest-tmp`，改用带 PID 的唯一 basetemp |

## 二、关键决策

1. **用官方 SDK v5，不自研 HTTP 上报**。Langfuse Cloud 自 2026-11-16 起
   `/api/public/ingestion` 只接收 scores，不再接收 trace；v5 是 OTel 原生，
   走 `/api/public/otel/v1/traces`（gzip OTLP）。照旧写 HTTP ingestion 会立刻过时。
2. **W11 的 `Tracer` Protocol 一个字没改**，只新增实现类。业务里所有
   `span()` / `@traced()` 埋点零改动，这正是 W11 留接口的价值。
3. **父子关系要用 SDK 的 observation id**。`start_observation(trace_context=...)`
   接受 32-hex trace id 与 16-hex parent id，但 SDK 会自己生成 observation id；
   直接填内部 `span_id` 会让云端父子树断掉。适配器维护
   `内部 span_id → SDK observation id` 映射，子 span 查表后再上报。
4. **任意 `X-Request-Id` → sha256 前 32 位**（合法 W3C id 原样透传）。
   同一报障 id 永远映射到同一云端 trace；原始 id 与云端 id 双双进 metadata。
5. **修 W11 脱敏误杀**：原 `sanitize()` 按 `"token"` 子串拦截，把
   `prompt_tokens` / `completion_tokens` 一起丢掉，真实 usage 从未进过 span，
   云端成本面板会恒为空。改成整数白名单放行，字符串值仍拦截。
6. **降级边界分两层**：启动期「配了 langfuse 却缺凭据 / 缺 SDK」fail fast；
   运行期 SDK 的 start / update / end 异常吞掉并告警，span 照常收尾，
   且 update 失败仍要 `end()`，避免 SDK 里留永不导出的悬挂 span。
7. **类型映射**：`llm.*` → generation（带 model / usage）、`tool.*` → tool、
   `agent.*` → agent、`rag.hybrid_recall` → retriever、其余 → span。
   `prompt_version` → version，异常 → `level=ERROR` + 类型名（不报 message）。
8. **脱敏**：只上报已 sanitize 的标量，events 只报名称不带参数，
   prompt / 文档片段 / 工具参数 / 输出原文 / 密钥一律不外传。

## 三、验证（本轮实跑）

```
uv sync --frozen                              → lock 与 pyproject 一致
uv run ruff check .                           → All checks passed
uv run pytest                                 → 251 passed（237 旧 + 1 + 13）
npm run check:sse                             → 13 组全过
npm run build                                 → 65 modules / 239.49 KB（gzip 75.48 KB）
scripts.eval_rag --check-baseline             → exit 0（掉分与噪声均为 0）
scripts.week12_langfuse_smoke --local         → 7 项断言全 OK，exit 0
bash scripts/ci-local.sh                      → 五项全绿
```

本地冒烟确实起了 mock OTLP 端点，解码真实 SDK 发出的 gzip OTLP 包，
断言 3 条 span、trace_id 一致、子 span 挂到根、generation 带
`usage_details`（input 12 / output 8）、原始 request id 进 metadata、
敏感原文未上报。等价于把云端接收前的整条链路跑通，只是最后一跳落在本地。

`ci-local.sh` 顺手修了一个坑：原先收尾 `rm -rf .pytest-tmp` 在受限环境会
被批量删除保护拦下、导致脚本后半段不执行；现在 basetemp 带 PID，无需删场。

## 四、真云冒烟（待 key）

```bash
export APP_TRACING_BACKEND=langfuse
export APP_LANGFUSE_PUBLIC_KEY=pk-lf-...      # 云控制台 Settings → API Keys
export APP_LANGFUSE_SECRET_KEY=sk-lf-...
# EU 默认 https://cloud.langfuse.com；US 换 https://us.cloud.langfuse.com
uv run python -m scripts.week12_langfuse_smoke --auth-check
```

脚本只读环境变量，不写文件、不打印 key、不进 git / CI。跑完打印
`X-Request-Id` 与 32-hex `trace_id`，到控制台 Traces 搜索即可。
拿到 key 后的验收点：控制台能看到一条 3 span 的耗时树，generation 上
有真实 token 数，metadata 里能按报障 id 找到这条请求。

## 五、剩余

- W12：pgvector 真库四步 + W7 eval A/B（未动）；
- W12 后半：`llm_usage` 表 / `/usage/summary` / 成本看板；
- W11 后半：韧性、OWASP 自查与注入对抗、prompt 版本化；
- W10 遗留：真实 LLM 流式冒烟（需 key 且本人在场）。
