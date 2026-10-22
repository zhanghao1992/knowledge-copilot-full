# 第 3 周 · SQL 练习指南

本周**不碰 ORM、不往 FastAPI 里接数据库**，目标是亲手写 SQL，把「表/关系/约束/索引/事务」练出手感。
分两步：先用零安装的 SQLite 敲熟，再用 Docker 起 PostgreSQL 跑同样的语句，体会差异。

## 文件说明

| 文件 | 内容 |
|---|---|
| `00_sqlite_schema.sql` | SQLite 建表：users / documents / audit_log + 外键级联 + 索引 |
| `01_seed.sql` | 测试数据：4 个用户、9 篇文档（赵六 0 篇，专门用于 LEFT JOIN） |
| `02_basic_crud.sql` | SELECT / WHERE / ORDER BY / 分页 / LIKE / UPDATE / DELETE（幂等） |
| `03_joins_aggregate.sql` | INNER/LEFT JOIN、GROUP BY、HAVING、COUNT |
| `04_constraints.sql` | 唯一/非空/外键约束报错 + 级联删除（前 3 条**故意报错**） |
| `05_index_explain.sql` | EXPLAIN QUERY PLAN：走索引 SEARCH vs 全表 SCAN |
| `06_transactions.sql` | BEGIN/COMMIT/ROLLBACK：成功事务 + 失败回滚 |
| `10_postgres_schema.sql` | Postgres 版建表（BIGSERIAL/VARCHAR/TIMESTAMPTZ） |
| `11_postgres_seed.sql` | PG 版数据 |
| `12_postgres_practice.sql` | PG 版 JOIN/级联/EXPLAIN ANALYZE/RETURNING |
| `reset_sqlite.sh` | 一键重建 `week3.db` 到初始状态（幂等，随时重跑） |

> `week3.db` 是生成出来的本地文件，已被 `.gitignore` 忽略，不进 git。

## 第一步：SQLite（推荐交互式敲）

```bash
# 方式 A：一键重建初始库
bash sql/week3/reset_sqlite.sh

# 方式 B：进入交互命令行，逐条手敲（学习效果最好）
sqlite3 sql/week3/week3.db
sqlite> .headers on
sqlite> .mode column
sqlite> .read sql/week3/00_sqlite_schema.sql
sqlite> .read sql/week3/01_seed.sql
sqlite> SELECT name FROM users;
sqlite> .quit
```

重点亲手观察：
1. `03` 里赵六在 LEFT JOIN 中 `doc_count=0`，在 INNER JOIN 中直接消失——理解 `COUNT(d.id)` 与 `COUNT(*)` 的区别。
2. `04` 前三条**就该报错**（唯一/非空/外键），这是数据库在拒绝脏数据；注意文件开头的 `PRAGMA foreign_keys = ON`（SQLite 默认关外键）。
3. `05` 对比有索引的 `SEARCH ... USING INDEX` 和没索引的 `SCAN`（全表扫描）。
4. `06` 失败事务回滚后，赵六仍是 1 篇——证明「做一半」不会留下脏数据。

## 第二步：PostgreSQL（用 Docker）

compose 固定的是 `postgres:16`（生产建议锁大版本）。

```bash
docker compose up -d db
docker compose exec -T db psql -U copilot -d copilot < sql/week3/10_postgres_schema.sql
docker compose exec -T db psql -U copilot -d copilot < sql/week3/11_postgres_seed.sql
docker compose exec -it db psql -U copilot -d copilot     # 进去后逐行敲 12_*.sql
```

和 SQLite 的差异（在 10/12 文件注释里也标了）：
- 自增主键：`INTEGER ... AUTOINCREMENT` → `BIGSERIAL`；类型：`TEXT` → `VARCHAR(n)`/`TIMESTAMPTZ`。
- PG **默认强制外键**，不需要 PRAGMA；但**不会自动给外键列建索引**，要手动 `CREATE INDEX`。
- 看执行计划用 `EXPLAIN ANALYZE`（真正执行并给耗时），结果是 `Index Scan` vs `Seq Scan`。
- 插入后当场拿新 id 用 `INSERT ... RETURNING id`（SQLite 用 `last_insert_rowid()`）。

> 拉镜像若因网络失败（Docker Hub 直连超时）：配置 Docker registry mirror，或在能联网时提前 `docker pull postgres:16`。
> 用完清理：`docker compose down`（保留数据）或 `docker compose down -v`（连数据卷一起删）。

## 建议你自己再写的 SQL（自测）

- 查「标题含『年假』且作者是张三或李四」的文档（`WHERE ... AND ... IN (...)`）。
- 统计每个用户的文档**总字数**（提示：`SUM(length(content))`，配合 LEFT JOIN）。
- 找出「有 2 篇及以上文档」的用户，按文档数倒序。
- 思考题：如果给 `documents.title` 建了唯一索引会有什么问题？（提示：测试数据里有两个不同用户都写了「年假」相关标题）
