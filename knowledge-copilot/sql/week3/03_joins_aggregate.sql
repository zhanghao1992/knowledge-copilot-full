-- =============================================================
-- 第 3 周 · 多表 JOIN 与聚合
-- =============================================================

-- 1) INNER JOIN：每篇文档 + 作者邮箱（没有作者的文档不会出现）
SELECT d.id AS doc_id, d.title, u.email AS owner_email
FROM documents d
INNER JOIN users u ON d.owner_id = u.id
ORDER BY d.id;

-- 2) LEFT JOIN：统计【每个用户】的文档数，赵六 0 篇也要显示
--    关键：数文档的 id（COUNT(d.id)），不是 COUNT(*)，否则赵六会被错误地数成 1
SELECT u.id AS user_id, u.name, COUNT(d.id) AS doc_count
FROM users u
LEFT JOIN documents d ON d.owner_id = u.id
GROUP BY u.id, u.name
ORDER BY u.id;

-- 3) GROUP BY + HAVING：只保留文档数大于 1 的用户
--    WHERE 在分组【前】过滤行，HAVING 在分组【后】过滤组
SELECT u.name, COUNT(d.id) AS doc_count
FROM users u
LEFT JOIN documents d ON d.owner_id = u.id
GROUP BY u.id, u.name
HAVING COUNT(d.id) > 1;

-- 4) 用 INNER JOIN 看「有文档的用户」及其文档数（赵六被排除，对比第 2 题）
SELECT u.name, COUNT(d.id) AS doc_count
FROM users u
INNER JOIN documents d ON d.owner_id = u.id
GROUP BY u.id, u.name;
