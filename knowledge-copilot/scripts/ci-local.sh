#!/usr/bin/env bash
# 第 11 周：本地一键复现 CI 的四项检查 + 检索 eval 门禁。
# 用法（仓库任意位置）：bash knowledge-copilot/scripts/ci-local.sh
# 与 GitHub Actions 的差别：本地用项目内临时目录跑 pytest（避开系统临时目录权限限制），
# 并额外写一份按日期存档的 eval 报告。
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
BACKEND="$ROOT/knowledge-copilot"
WEB="$ROOT/knowledge-copilot-web"

echo "=== [1/5] 后端 ruff ==="
cd "$BACKEND"
export UV_CACHE_DIR="$PWD/.uv-cache"
uv run ruff check .

echo "=== [2/5] 后端 pytest ==="
mkdir -p "$PWD/.pytest-tmp"
# basetemp 带进程号保证唯一：不再用 rm -rf 清场（受限环境会拦批量删除，
# 也可能误删并行任务的临时文件）。残留目录已被 .gitignore 忽略。
uv run pytest -q --disable-warnings --basetemp="$PWD/.pytest-tmp/ci-local-$$"

echo "=== [3/5] 前端 SSE 分帧回归 ==="
cd "$WEB"
npm run check:sse

echo "=== [4/5] 前端构建 ==="
npm run build

echo "=== [5/5] 检索层 eval 门禁（真实 embedding，零 LLM 费用）==="
cd "$BACKEND"
uv run python -m scripts.eval_rag --check-baseline

echo "✅ 本地 CI 全绿（与 .github/workflows/ci.yml 同口径）"
