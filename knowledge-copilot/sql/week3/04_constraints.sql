-- =============================================================
-- 第 3 周 · 约束：观察数据库如何拒绝脏数据、外键如何级联
-- 可重复执行：前三条故意报错（不改动数据），级联删除用事务回滚保护
-- =============================================================

-- SQLite 默认关闭外键！每个连接都要先打开，否则下面的外键约束和 CASCADE 不生效
PRAGMA foreign_keys = ON;

-- 1) 唯一约束：预期报错 UNIQUE constraint failed: users.email
INSERT INTO users (email, name) VALUES ('zhangsan@x.com', '假张三');

-- 2) 非空约束：预期报错 NOT NULL constraint failed: users.name
INSERT INTO users (email, name) VALUES ('nobody@x.com', NULL);

-- 3) 外键约束：预期报错 FOREIGN KEY constraint failed（owner_id=99 不存在）
INSERT INTO documents (title, owner_id) VALUES ('找不到作者的文档', 99);

-- 4) 级联删除演示（用事务包住再回滚，方便你反复跑而不破坏初始数据）
--    王五 id=3 有两篇文档；删除用户后，ON DELETE CASCADE 应自动删掉它们
BEGIN;
DELETE FROM users WHERE id = 3;
SELECT '删除王五后，剩余用户' AS step;
SELECT id, name FROM users;
SELECT '王五的文档应已被级联删除（下面应为空）' AS step;
SELECT id, title, owner_id FROM documents WHERE owner_id = 3;
ROLLBACK;   -- 演示完回滚；真实要删就改成 COMMIT

SELECT '回滚后：王五及其文档都还在（王五文档数应为 2）' AS step;
SELECT COUNT(*) AS wangwu_docs FROM documents WHERE owner_id = 3;
