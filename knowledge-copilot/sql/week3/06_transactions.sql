-- =============================================================
-- 第 3 周 · 事务：一组操作要么全成，要么全败
-- 成功事务做了幂等保护（NOT EXISTS），整个文件可以反复执行
-- =============================================================

-- 记录事务前每个用户的文档数（赵六应为 0）
SELECT '事务前' AS step, u.name, COUNT(d.id) AS doc_count
FROM users u LEFT JOIN documents d ON d.owner_id = u.id
GROUP BY u.id ORDER BY u.id;

-- 成功事务：给赵六(id=4)建一篇文档 + 写一条审计日志，一起提交。
-- NOT EXISTS 让它只在还没建过时插入，保证可重复执行。
BEGIN;
INSERT INTO documents (title, content, owner_id)
SELECT '赵六的第一篇', '通过事务创建', 4
WHERE NOT EXISTS (
    SELECT 1 FROM documents WHERE owner_id = 4 AND title = '赵六的第一篇'
);
INSERT INTO audit_log (action, doc_id)
    SELECT 'doc_created', id FROM documents
    WHERE owner_id = 4 AND title = '赵六的第一篇';
COMMIT;

SELECT '成功事务后：赵六应有 1 篇' AS step;
SELECT COUNT(*) AS zhaoliu_docs FROM documents WHERE owner_id = 4;
SELECT * FROM audit_log;

-- 失败事务：文档插入成功，但随后故意插一条违反 NOT NULL 的审计日志。
-- 关键是看：最后 ROLLBACK 后，前面那条文档也不会留下。
BEGIN;
INSERT INTO documents (title, content, owner_id)
    VALUES ('应该被回滚的文档', '这条不会真正入库', 4);
INSERT INTO audit_log (action) VALUES (NULL);   -- action NOT NULL，必失败
-- 在 sqlite3 里上面这行会报错；报错后手动执行下面这行完成回滚：
ROLLBACK;

SELECT '回滚后：赵六仍应是 1 篇（脏文档没有留下）' AS step;
SELECT COUNT(*) AS zhaoliu_docs FROM documents WHERE owner_id = 4;
