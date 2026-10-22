-- =============================================================
-- 第 3 周 · 索引：用 EXPLAIN 看见全表扫描 vs 走索引
-- 00 建表时已经 CREATE INDEX idx_documents_owner ON documents(owner_id)
-- 这里对比「有索引的列」和「没索引的列」的查询计划
-- =============================================================

-- 走索引：owner_id 上有 idx_documents_owner
-- 预期计划里出现 ...USING INDEX... / SEARCH ... USING INDEX
EXPLAIN QUERY PLAN
SELECT id, title FROM documents WHERE owner_id = 1;

-- 没有索引的列 title：预期看到 SCAN documents（全表扫描）
EXPLAIN QUERY PLAN
SELECT id, title FROM documents WHERE title = '事务与 ACID';

-- 给 title 补一个索引后再看（对比上一条）
CREATE INDEX IF NOT EXISTS idx_documents_title ON documents(title);
EXPLAIN QUERY PLAN
SELECT id, title FROM documents WHERE title = '事务与 ACID';

-- 排序也可能用上索引（按有索引的 owner_id 排序）
EXPLAIN QUERY PLAN
SELECT id FROM documents ORDER BY owner_id;
