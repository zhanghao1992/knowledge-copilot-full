-- =============================================================
-- 第 3 周 · PostgreSQL 练习：JOIN/聚合/约束/索引/事务
-- 查询语句和 SQLite 几乎一样；差异点单独标注
-- =============================================================

-- ---------- JOIN 与聚合 ----------
SELECT d.id AS doc_id, d.title, u.email AS owner_email
FROM documents d
INNER JOIN users u ON d.owner_id = u.id
ORDER BY d.id;

-- 每个用户文档数（赵六 0 篇）。Postgres 中 u.id 是主键，GROUP BY u.id 即可
SELECT u.id AS user_id, u.name, COUNT(d.id) AS doc_count
FROM users u
LEFT JOIN documents d ON d.owner_id = u.id
GROUP BY u.id
ORDER BY u.id;

SELECT u.name, COUNT(d.id) AS doc_count
FROM users u
INNER JOIN documents d ON d.owner_id = u.id
GROUP BY u.id
HAVING COUNT(d.id) > 1;

-- ---------- 约束（预期报错，逐条单独执行观察）----------
-- INSERT INTO users (email, name) VALUES ('zhangsan@x.com', '假张三');  -- 唯一约束
-- INSERT INTO documents (title, owner_id) VALUES ('孤儿', 99);          -- 外键约束

-- 级联删除：删王五(id=3)，其文档应自动消失
BEGIN;
DELETE FROM users WHERE id = 3;
SELECT count(*) AS wangwu_docs_after_cascade FROM documents WHERE owner_id = 3;  -- 0
ROLLBACK;  -- 演示完回滚，保留数据；想真删就把 ROLLBACK 改成 COMMIT

-- ---------- 索引：EXPLAIN（Postgres 用 EXPLAIN ANALYZE 会真正执行并给耗时）----------
EXPLAIN ANALYZE SELECT id, title FROM documents WHERE owner_id = 1;   -- 期望 Index Scan
EXPLAIN ANALYZE SELECT id, title FROM documents WHERE title = '事务与 ACID';  -- title 无索引：Seq Scan

-- ---------- 事务（注意：Postgres 没有 last_insert_rowid()）----------
BEGIN;
INSERT INTO documents (title, content, owner_id) VALUES ('PG 事务文档', '一起提交', 4)
    RETURNING id;            -- RETURNING 当场拿回新 id（PG 特色，等价 SQLite last_insert_rowid）
INSERT INTO audit_log (action, doc_id)
    SELECT 'doc_created', id FROM documents WHERE title = 'PG 事务文档' AND owner_id = 4;
COMMIT;

SELECT count(*) AS zhaoliu_docs FROM documents WHERE owner_id = 4;
SELECT * FROM audit_log;
