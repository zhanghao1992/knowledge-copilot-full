-- =============================================================
-- 第 3 周 · 基础查询练习（SELECT / WHERE / ORDER BY / 分页 / LIKE）
-- 每条都可以在 sqlite3 里单独执行，观察结果
-- =============================================================

-- 1) 查所有用户（开发时才用 SELECT *，生产明确列出列）
SELECT * FROM users;

-- 2) 只取需要的列 + 条件过滤
SELECT id, email FROM users WHERE name = '张三';

-- 3) 张三的全部文档
SELECT id, title FROM documents WHERE owner_id = 1;

-- 4) 按 id 倒序，取最新 3 条
SELECT id, title, owner_id FROM documents ORDER BY id DESC LIMIT 3;

-- 5) 分页：第 1 页（跳过 0 条取 3 条）和第 2 页（跳过 3 条）
SELECT id, title FROM documents ORDER BY id ASC LIMIT 3 OFFSET 0;
SELECT id, title FROM documents ORDER BY id ASC LIMIT 3 OFFSET 3;

-- 6) 模糊匹配：标题含「年假」
SELECT id, title, owner_id FROM documents WHERE title LIKE '%年假%';

-- 7) UPDATE 演示：放进事务最后回滚，方便你反复跑而不改脏数据。
--    实际使用时把 ROLLBACK 换成 COMMIT 才会真正落库。
BEGIN;
UPDATE documents SET title = 'REST 设计规范（修订）' WHERE id = 4;
SELECT id, title FROM documents WHERE id = 4;   -- 事务内看到的是改过的值
ROLLBACK;
SELECT id, title FROM documents WHERE id = 4;   -- 回滚后恢复原样

-- 8) DELETE 的幂等：删存在的行返回变化行数 1，再删一次是 0（不报错）。
--    同样用回滚保护初始数据。
BEGIN;
DELETE FROM documents WHERE id = 9;
SELECT changes() AS deleted_rows_first_time;    -- 1
DELETE FROM documents WHERE id = 9;
SELECT changes() AS deleted_rows_second_time;   -- 0，幂等
ROLLBACK;
