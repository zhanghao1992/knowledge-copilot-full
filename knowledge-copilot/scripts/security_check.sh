#!/usr/bin/env bash
# 第 4 周 · A/B 越权（IDOR）与认证授权实验。
#
# 这个脚本验证什么：后端「只认 token 不信请求体」的安全边界是否真的生效。
# 它自己不起服务，而是对一个已经运行的 FastAPI 服务发真实 HTTP 请求，
# 模拟两个用户 alice / bob 互相攻击，断言关键安全行为：
#   1) 请求体伪造 owner_id 被忽略（属主只取自 JWT，不信前端传值）
#   2) B 读/改/删 A 的文档一律 404（注意是 404 不是 403：
#      直接告诉攻击者「资源存在但不归你」会泄露资源存在性）
#   3) A 自己仍可正常访问（200），证明 404 是权限隔离而非功能坏了
#   4) 匿名写操作 401（未认证：你是谁？）
#   5) 普通用户访问管理接口 403（已认证但角色不够：RBAC，你不许干这个）
#
# 前置条件：
#   - 本机有 curl、python3（解析 JSON 用，不依赖 jq）；
#   - 服务已启动且数据库可连（Docker 的 kc-postgres，宿主机端口 5434）。
#
# 用法（终端 1，在项目根目录 knowledge-copilot/ 下）：
#   export UV_CACHE_DIR="$PWD/.uv-cache"        # 避开 uv 系统缓存权限坑
#   uv run uvicorn app.main:app --reload        # 先启动服务
# 用法（终端 2，同一个目录）：
#   bash scripts/security_check.sh               # 默认 http://127.0.0.1:8000/api/v1
#   BASE_URL=http://127.0.0.1:8000/api/v1 bash scripts/security_check.sh
#
# 怎样算实验通过：最后一行打印「结果：8 通过 / 0 失败」，退出码为 0。
# 注册步骤显示 409 是正常的（用户上次已注册），脚本会继续走登录，不影响结果。

# set -euo pipefail：bash 严格模式三连，等价于「别让任何错误悄悄滑过去」
#   -e 任一步失败立即退出；-u 用了未定义变量立即报错；
#   -o pipefail 管道里任一环失败整条管道算失败（默认只看最后一环）。
set -euo pipefail

# ${VAR:-默认值}：环境变量没设就用默认值。前端类比：process.env.BASE_URL ?? '...'
BASE_URL="${BASE_URL:-http://127.0.0.1:8000/api/v1}"
# 通过/失败计数器，最后汇总；最后一行用 [ "$FAIL" -eq 0 ] 决定进程退出码
PASS=0; FAIL=0

# req METHOD PATH TOKEN JSON_BODY  -> 状态码写入全局 $CODE，响应体写入 $BODY
# 这是全脚本唯一的请求封装，等价于前端测试里的一个 request() helper。
req() {
  # $1 $2 是位置参数；${3:-} 表示第 3 个参数没传时当空串（匿名请求不带 token）
  local method="$1" path="$2" token="${3:-}" data="${4:-}"
  # curl 参数逐个解释：
  #   -s                        silent，不打印进度条（脚本里要的是干净输出）
  #   -o 文件                   把响应体写到文件，而不是 stdout
  #   -w '%{http_code}'         让 curl 最后只把 HTTP 状态码打到 stdout
  #   -X METHOD                 指定请求方法
  # 所以命令替换 $(curl ...) 拿到的恰好是三位状态码，如 200 / 404。
  local args=(-s -o /tmp/kc_sec_body -w '%{http_code}' -X "$method" "$BASE_URL$path")
  # 带 token 时加 Authorization 头；JWT 就放在 Bearer 后面（和前端 fetch 一样）
  [ -n "$token" ] && args+=(-H "Authorization: Bearer $token")
  if [ -n "$data" ]; then
    # -H 设置 JSON 内容类型；-d 是请求体，给了 -d 时 curl 本会默认 POST，
    # 这里仍显式用上面的 -X "$method"，保证 PATCH/DELETE 也能正确发出
    args+=(-H 'Content-Type: application/json' -d "$data")
  fi
  CODE="$(curl "${args[@]}")"
  BODY="$(cat /tmp/kc_sec_body)"
}

check() { # desc expected actual —— 断言实际状态码等于期望，不符就把响应体打出来辅助排查
  if [ "$2" = "$3" ]; then echo "PASS  $1 ($3)"; PASS=$((PASS+1));
  else echo "FAIL  $1 — 期望 $2 实际 $3  body=$BODY"; FAIL=$((FAIL+1)); fi
}

json_get() { # 从 stdin 的 JSON 取字段：echo '{"id":1}' | json_get id -> 1
  # 用 python3 解析 JSON（macOS 自带，避免要求额外安装 jq）；
  # .get(字段, "") 保证字段缺失时打印空串而不是抛异常。
  python3 -c 'import sys,json;print(json.load(sys.stdin).get(sys.argv[1],""))' "$1"
}

# ---- 准备阶段：造两个真人用户 alice / bob，拿到各自的 JWT ----
echo "== 注册/登录两个用户（重复运行时注册报 409 可忽略） =="
for u in alice bob; do
  # 第 3 个参数传 "" 表示匿名请求（注册/登录本来就不需要 token）
  req POST /auth/register "" "{\"email\":\"$u@x.com\",\"password\":\"pw123456\",\"name\":\"$u\"}"
  echo "  register $u -> $CODE"
done
# 登录返回 {"access_token": "...", "token_type": "bearer"}，用 json_get 抠出 JWT
req POST /auth/login "" '{"email":"alice@x.com","password":"pw123456"}'
ALICE_TOKEN="$(printf '%s' "$BODY" | json_get access_token)"
req POST /auth/login "" '{"email":"bob@x.com","password":"pw123456"}'
BOB_TOKEN="$(printf '%s' "$BODY" | json_get access_token)"
# 拿 alice 的真实用户 id，后面要验证「新建文档的 owner_id 等于这个 id」
req GET /auth/me "$ALICE_TOKEN"; ALICE_ID="$(printf '%s' "$BODY" | json_get id)"
echo "  alice id=$ALICE_ID"

# ---- 攻击 1（2 个 PASS）：请求体里硬塞 owner_id=99999，后端必须无视 ----
# 这是经典越权抓手：属主身份只能来自服务端验签后的 JWT，
# 一旦后端采信请求体里的 owner_id，任何人都能把文档挂到别人名下。
echo
echo "== 1) 伪造 owner_id 必须被忽略 =="
req POST /documents "$ALICE_TOKEN" '{"title":"A 的私密文档","content":"secret","owner_id":99999}'
check "伪造 owner_id 建文档返回 201" 201 "$CODE"   # PASS 1：请求本身成功
DOC_ID="$(printf '%s' "$BODY" | json_get id)"
REAL_OWNER="$(printf '%s' "$BODY" | json_get owner_id)"
# PASS 2：返回体里的属主必须是登录的 alice，而不是伪造的 99999
[ "$REAL_OWNER" = "$ALICE_ID" ] && { echo "PASS  文档属主=登录用户 $REAL_OWNER（非 99999）"; PASS=$((PASS+1)); } \
  || { echo "FAIL  文档属主被污染为 $REAL_OWNER"; FAIL=$((FAIL+1)); }

# ---- 攻击 2（3 个 PASS）：bob 拿 alice 文档的 id 尝试读/改/删 ----
# 三种方法全部应 404：后端先按 文档id+当前用户 过滤，查不到就当「不存在」，
# 不返回 403，避免 bob 通过状态码差异枚举出哪些文档 id 真实存在。
echo
echo "== 2) B 对 A 的文档越权，一律 404 =="
req GET "/documents/$DOC_ID" "$BOB_TOKEN";        check "B 读 A 文档 -> 404" 404 "$CODE"
req PATCH "/documents/$DOC_ID" "$BOB_TOKEN" '{"title":"被 B 改了"}'; check "B 改 A 文档 -> 404" 404 "$CODE"
req DELETE "/documents/$DOC_ID" "$BOB_TOKEN";     check "B 删 A 文档 -> 404" 404 "$CODE"

# ---- 对照（1 个 PASS）：alice 本人访问同一个 id 必须 200 ----
# 这一步是对照组：证明上面 3 个 404 是「隔离生效」而不是「接口坏了/文档没建成」。
echo
echo "== 3) 属主 A 自己访问正常 =="
req GET "/documents/$DOC_ID" "$ALICE_TOKEN"; check "A 读自己文档 -> 200" 200 "$CODE"

# ---- 攻击 4（1 个 PASS）：完全不带 token 的匿名写操作 ----
# 期望 401 Unauthorized：请求在认证依赖（get_current_user 一类）处就被拦下。
echo
echo "== 4) 匿名写操作 =="
req POST /documents "" '{"title":"匿名文档"}'; check "匿名建文档 -> 401" 401 "$CODE"

# ---- 攻击 5（1 个 PASS）：已登录的普通用户碰管理员接口 ----
# 401 问「你是谁」，403 说「我知道你是谁，但你角色不够」——
# alice 是 role=user，访问 /admin/users 必须 403，这就是 RBAC 角色校验。
echo
echo "== 5) RBAC：普通用户访问管理接口 =="
req GET /admin/users "$ALICE_TOKEN"; check "普通用户访问 /admin/users -> 403" 403 "$CODE"

# 汇总：共 8 个 PASS（2 + 3 + 1 + 1 + 1）
echo
echo "结果：$PASS 通过 / $FAIL 失败"
# 最后的测试命令：失败数为 0 时退出码 0（CI 可据此判定通过），否则退出码 1
[ "$FAIL" -eq 0 ]
