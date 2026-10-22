#!/usr/bin/env bash
# 一键重建第 3 周的 SQLite 练习库（幂等：随时重跑恢复初始数据）
# 用法：bash sql/week3/reset_sqlite.sh
set -euo pipefail

# 切到项目根目录（脚本在 sql/week3/ 下）
cd "$(dirname "$0")/../.."

DB="sql/week3/week3.db"
rm -f "$DB"

echo ">> 建表 + 灌数据"
sqlite3 "$DB" < sql/week3/00_sqlite_schema.sql
sqlite3 "$DB" < sql/week3/01_seed.sql

echo ">> 自检：各用户文档数（期望 张三4 李四3 王五2 赵六0）"
sqlite3 -header -column "$DB" "
SELECT u.name, COUNT(d.id) AS doc_count
FROM users u LEFT JOIN documents d ON d.owner_id = u.id
GROUP BY u.id ORDER BY u.id;"

echo ">> 完成。进入交互：sqlite3 $DB"
