#!/usr/bin/env bash
# 第 4 周 · A/B 越权（IDOR）与认证授权实验。
# 针对一个已运行的服务发起真实 HTTP 请求，断言关键安全行为：
#   1) 请求体伪造 owner_id 被忽略（属主取自 JWT）
#   2) B 读/改/删 A 的文档一律 404（不泄露资源存在性）
#   3) A 自己仍可正常访问（200）
#   4) 匿名写操作 401
#   5) 普通用户访问管理接口 403（RBAC）
#
# 用法：
#   uv run uvicorn app.main:app --reload        # 先启动服务
#   bash scripts/security_check.sh               # 默认 http://127.0.0.1:8000/api/v1
#   BASE_URL=http://127.0.0.1:8000/api/v1 bash scripts/security_check.sh
set -euo pipefail

BASE_URL="${BASE_URL:-http://127.0.0.1:8000/api/v1}"
PASS=0; FAIL=0

# req METHOD PATH TOKEN JSON_BODY  -> 打印 HTTP 状态码，响应体写入 $BODY
req() {
  local method="$1" path="$2" token="${3:-}" data="${4:-}"
  local args=(-s -o /tmp/kc_sec_body -w '%{http_code}' -X "$method" "$BASE_URL$path")
  [ -n "$token" ] && args+=(-H "Authorization: Bearer $token")
  if [ -n "$data" ]; then
    args+=(-H 'Content-Type: application/json' -d "$data")
  fi
  CODE="$(curl "${args[@]}")"
  BODY="$(cat /tmp/kc_sec_body)"
}

check() { # desc expected actual
  if [ "$2" = "$3" ]; then echo "PASS  $1 ($3)"; PASS=$((PASS+1));
  else echo "FAIL  $1 — 期望 $2 实际 $3  body=$BODY"; FAIL=$((FAIL+1)); fi
}

json_get() { # 从 stdin 的 JSON 取字段
  python3 -c 'import sys,json;print(json.load(sys.stdin).get(sys.argv[1],""))' "$1"
}

echo "== 注册/登录两个用户（重复运行时注册报 409 可忽略） =="
for u in alice bob; do
  req POST /auth/register "" "{\"email\":\"$u@x.com\",\"password\":\"pw123456\",\"name\":\"$u\"}"
  echo "  register $u -> $CODE"
done
req POST /auth/login "" '{"email":"alice@x.com","password":"pw123456"}'
ALICE_TOKEN="$(printf '%s' "$BODY" | json_get access_token)"
req POST /auth/login "" '{"email":"bob@x.com","password":"pw123456"}'
BOB_TOKEN="$(printf '%s' "$BODY" | json_get access_token)"
req GET /auth/me "$ALICE_TOKEN"; ALICE_ID="$(printf '%s' "$BODY" | json_get id)"
echo "  alice id=$ALICE_ID"

echo
echo "== 1) 伪造 owner_id 必须被忽略 =="
req POST /documents "$ALICE_TOKEN" '{"title":"A 的私密文档","content":"secret","owner_id":99999}'
check "伪造 owner_id 建文档返回 201" 201 "$CODE"
DOC_ID="$(printf '%s' "$BODY" | json_get id)"
REAL_OWNER="$(printf '%s' "$BODY" | json_get owner_id)"
[ "$REAL_OWNER" = "$ALICE_ID" ] && { echo "PASS  文档属主=登录用户 $REAL_OWNER（非 99999）"; PASS=$((PASS+1)); } \
  || { echo "FAIL  文档属主被污染为 $REAL_OWNER"; FAIL=$((FAIL+1)); }

echo
echo "== 2) B 对 A 的文档越权，一律 404 =="
req GET "/documents/$DOC_ID" "$BOB_TOKEN";        check "B 读 A 文档 -> 404" 404 "$CODE"
req PATCH "/documents/$DOC_ID" "$BOB_TOKEN" '{"title":"被 B 改了"}'; check "B 改 A 文档 -> 404" 404 "$CODE"
req DELETE "/documents/$DOC_ID" "$BOB_TOKEN";     check "B 删 A 文档 -> 404" 404 "$CODE"

echo
echo "== 3) 属主 A 自己访问正常 =="
req GET "/documents/$DOC_ID" "$ALICE_TOKEN"; check "A 读自己文档 -> 200" 200 "$CODE"

echo
echo "== 4) 匿名写操作 =="
req POST /documents "" '{"title":"匿名文档"}'; check "匿名建文档 -> 401" 401 "$CODE"

echo
echo "== 5) RBAC：普通用户访问管理接口 =="
req GET /admin/users "$ALICE_TOKEN"; check "普通用户访问 /admin/users -> 403" 403 "$CODE"

echo
echo "结果：$PASS 通过 / $FAIL 失败"
[ "$FAIL" -eq 0 ]
