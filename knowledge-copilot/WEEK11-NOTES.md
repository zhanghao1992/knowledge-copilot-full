# 第 11 周 · 观测 / eval 进 CI / 向量库骨架（前三组已交付）

> 三次拍板：① pgvector 只做「开关 + 新实现」，真实 PG 验证留 W12；
> ② CI 直接建 GitHub Actions，但 PR 不跑真实 embedding；
> ③ Langfuse 先做可插拔 tracing 接口，不注册云账号、不装 SDK
> （W12 已按这个接口补上云后端，见后端 README「第 12 周」）。
> 本轮全部离线可复现，零 LLM 费用、零密钥落盘。

## 一、交付分组

| 组 | 内容 | 提交 |
|---|---|---|
| A · pgvector 骨架 | `vector_backend` 开关、`PgVectorStore`、DDL / 搬迁脚本、11 个离线单测 | `776482c` |
| B · eval 进 CI | `.github/workflows/ci.yml`、基线门禁、`ci-local.sh`、10 个门禁单测 | `d047068` |
| C · 可插拔 tracing | `app/observability/`、全链路埋点、脱敏、10 个离线单测、文档同步 | 本组 |

三组按「可独立回滚」拆分，一起推送 `origin/main`。

## 二、决策 1：pgvector 不接真库

W11 只交付可切换的骨架，不动 compose、不连真实 PostgreSQL、不跑召回 A/B。
原因：真库要等 W12 换 `pgvector/pgvector:pg18` 镜像，提前接会让 W11 的
eval 数字失去可比性。关键约定：

- 同步 `VectorStore` Protocol + 可注入 `SqlExecutor`，SQL 语义全部离线可测
  （`WHERE owner_id` 属主隔离、`<=>` 余弦排序、先删后插幂等）；
- 切到 `pgvector` 但没执行器时**明确报错**，绝不静默回退 Chroma；
- 维度 / NaN 校验全部前置于 DELETE，避免坏向量「删光旧块却没写回」。

`--dry-run` 读到本地 Chroma 5 篇 / 12 块、维度全 512（与 DDL 对齐）；
`--apply` 按预期提示 W12 未接执行器并 exit 2。W12 四步见后端 README。

## 三、决策 2：eval 进 CI，但 PR 不跑真实 embedding

**为什么这样切**：PR 的价值是几分钟内给确定性反馈。真实 bge-small 首次要下载
模型与 torch 依赖，HF 网络抖动会刷红与代码无关的 PR；而离线检索链路由
pytest 覆盖。所以：

- PR / push：`backend`（ruff + pytest）、`frontend`（check:sse + build）；
- push main / 每日夜间 / 手动：`retrieval-eval` 跑真实 embedding 的检索层
  Recall@4 / MRR + 无答案型空召回，带 HuggingFace 缓存，`--check-baseline`
  掉分超 0.02 或出现噪声召回即 **exit 1**；
- 全程不调用问答 LLM、CI 不持有任何 API key。

基线由本地真实 eval 生成（`evals/baseline_retrieval_metrics.json`）：
17 题（12 独立可答 / 2 追问 / 3 无答案），`vector` 与 `hybrid` 的
Recall@4 / MRR 均 **1.0**，3 条无答案题全部空召回。
`compare_with_baseline` 是纯函数：占位行（rerank 未启用）跳过，
缺配置或本次指标不可计分一律算违规，防止「干脆不跑」蒙混过关。

```bash
bash scripts/ci-local.sh                                  # 本地一键复现（含 eval）
uv run python -m scripts.eval_rag --update-baseline      # 人工确认数字后更新基线
uv run python -m scripts.eval_rag --check-baseline       # 门禁
```

## 四、决策 3：Langfuse 先做接口，不接云平台（W12 已补云后端）

`Tracer` Protocol 只有 `start` / `finish` 两个方法。W12 已按这个约定新增
`LangfuseTracer` 并在 `configure_tracer()` 注册，业务埋点一行未改——接口价值兑现。

- 后端：`noop`（默认，零存储零上报）/ `memory`（本地排查与测试 `export()`）/
  `langfuse`（W12：langfuse 5.x OTLP 上报）；缺凭据 / 缺 SDK 仍**明确报错**，
  不静默降级；
- 埋点：`http.request` 根 → `rag.answer` / `rag.hybrid_recall` →
  `llm.chat` / `llm.stream_chat`（TTFT、真实 usage）→
  `agent.tool_loop` / `tool.<name>`；标签含 `user_id` / `feature` /
  `prompt_version` / `request_id`；
- 脱敏：`sanitize` 丢弃 prompt / 文档片段 / 工具参数 / 输出原文 / 密钥类键名，
  超长字符串换成长度，异常只记类型不记 message；
- 异常路径标 `error` 且保证 `end()`；`CancelledError` 属 BaseException 不捕获
  （W10 的教训），但 `finally` 仍收尾 span。

一条真实 trace（本地 `memory` 后端，`GET /api/v1/health`，
请求头 `X-Request-Id: demo-trace`）：

```json
[
  {
    "trace_id": "demo-trace",
    "span_id": "9693f52cffac4f42",
    "parent_span_id": null,
    "name": "http.request",
    "duration_ms": 1.254,
    "status": "ok",
    "attributes": {
      "user_id": null,
      "feature": "api",
      "prompt_version": "w11-v1",
      "request_id": "demo-trace",
      "method": "GET",
      "path": "/api/v1/health",
      "status_code": 200
    },
    "events": []
  }
]
```

读法：`trace_id` 就是用户报障时给的 id；线上一次 RAG 问答会在同一
`trace_id` 下多出 `rag.answer` / `rag.hybrid_recall` / `llm.chat` 子 span，
用 `parent_span_id` 串成耗时树，正好定位「慢在检索还是慢在模型」。
本轮还没接真实平台，所以上面是本地 `memory` 后端的导出，没有云端 trace 链接。
W12 已补 `LangfuseTracer`：本地 OTLP 端到端冒烟能验证同一条 trace 树；真云链接
待拿到云 key 跑 `scripts/week12_langfuse_smoke.py --auth-check` 后补。

## 五、踩坑记录

1. **ruff B039**：`ContextVar` 的 default 不能放对象实例（frozen dataclass 也算），
   改成 `None` 占位、读取时再构造默认值。
2. **多个 early return 的函数怎么埋点**：`answer_question` 有两处拒答短路，
   手工包 `with span` 要把整个函数体缩进一层、极易漏；改用 `@traced`
   装饰器整段包住，并从返回值白名单里挑 `hit_count` / `sources_count` 补记。
3. **X-Request-Id 曾经有四份**：中间件只在 header 存在时回写、路由依赖自己
   再生成 uuid，日志与 trace 对不上。现在中间件生成后写入 `request.state`，
   `get_request_id` 复用它，响应头 / 响应体 / `trace_id` 三处一致。
4. **门禁占位行**：rerank 默认关闭时该行是字符串 `(未启用)`，
   当成 0 分会把 CI 永久刷红；缺配置则相反要判违规。
5. **numpy 真值歧义 / 校验顺序**（A 组）：`embeddings or []` 遇 ndarray 抛错；
   维度校验原在 DELETE 之后，坏向量会静默丢索引。都已修并加回归。
6. **W11 脱敏误杀 token 计数（W12 接云时才发现）**：`sanitize()` 把键名含
   `"token"` 的字段一律丢弃，`llm.chat` / `llm.stream_chat` 里
   `set(prompt_tokens=...)` 从来没真正进过 span，云端 `usage_details` 恒为空。
   W12 改成整数白名单放行（`prompt/completion/total_tokens`），字符串值仍拦截。

## 六、验证

```
ruff check .                                    → All checks passed
pytest                                         → 237 passed（206 旧 + 11 + 10 + 10）
W12 接 Langfuse 后                             → 251 passed（+1 脱敏回归 +13 云后端单测）
npm run check:sse                              → 13 组全过
npm run build                                  → 65 modules，239.49 KB / gzip 75.48 KB
scripts.eval_rag --check-baseline              → exit 0（掉分与噪声均为 0）
scripts.week11_pgvector_migrate --dry-run      → 5 篇 / 12 块，维度全 512
```

## 七、W12 与 W11 后半轮待办

- W12：换 `pgvector/pgvector:pg18` → 执行 schema.sql → 注入 `SqlExecutor` →
  `--apply` 搬迁 + Recall@4 / MRR A/B；~~Langfuse 云免费档接入~~ ✅ 已交付
  （本地 OTLP 端到端冒烟通过，真云冒烟待云 key）；
- W11 后半（按「完成且上线 > 清单全勾」可顺延）：`llm_usage` 表与
  `/usage/summary`、成本看板、分层超时 / 熔断 / 限流 / 降级、
  OWASP LLM Top 10 自查与注入对抗、prompt 集中与版本化、
  MCP 接真实混合检索；
- W10 遗留：真实 LLM 流式冒烟（需 key 且本人在场）。

课程要求的「一条真实 trace 分析 + 一次 eval 回归 + 一次注入实验」里，
前两项已有可复现记录（本文件 §3 / §4），注入实验留 W11 后半轮补。
