# 第 3 周 · 关系数据库与 SQL 从零

> 上周的数据存在内存 list 里，服务一重启全没。本周让数据**持久化**到真正的数据库，并且**亲手写 SQL**——
> 这是后端最硬的地基，也是以后用 ORM、做 RAG 向量检索、排查性能问题的根。前端同学普遍缺这一块，本周放慢、做透。
> 先用零安装的 **SQLite**（一个文件就是一个库）学 SQL，再平滑切到生产级的 **PostgreSQL**（用 Docker 起，这周也会第一次用 Docker）。
> 交付物：用纯 SQL 建 users/documents 两表，手写增删改查、JOIN、聚合、分页，理解索引和事务，并用 `EXPLAIN` 看见索引的作用。

---

## 1. 本周目标

- [ ] 理解数据库、表、行、列、主键、外键、关系（一对多）是什么
- [ ] 会用 `sqlite3` 命令行建库建表、插入、查询
- [ ] 手写 SQL：`SELECT/WHERE/ORDER BY/LIMIT/OFFSET/INSERT/UPDATE/DELETE`
- [ ] 多表 `JOIN`（INNER/LEFT）、`GROUP BY` 聚合、`COUNT`
- [ ] 理解范式与为什么要拆表（不要把所有信息塞一个 JSON 列）
- [ ] 理解索引：为什么让查询变快、代价是什么；用 `EXPLAIN ANALYZE` 对比
- [ ] 理解事务（ACID 直觉）：一组语句要么全成要么全败
- [ ] 用 Docker 起 PostgreSQL，把同样的 SQL 在 Postgres 上跑一遍，感受与 SQLite 的异同

---

## 2. 概念对照（前端视角）

| 你熟悉的 | 数据库概念 |
|---|---|
| 一个 JS 数组 `users=[]`，重启就没 | 数据库：**持久化在磁盘**、程序重启/关机数据还在 |
| 一个对象 `{id, name}` 的形状（TS interface） | **表结构（schema）**：列名 + 数据类型 + 约束 |
| 数组里的一个对象 | **一行（row / record）** |
| 对象的某个字段 | **一列（column）** |
| `arr.find(u => u.id === 1)` | `SELECT ... WHERE id = 1` |
| `.filter().map().sort()` | `WHERE / SELECT / ORDER BY` |
| 用 id 引用另一个对象 | **外键（foreign key）**：一行指向另一张表的行 |
| `Map` / 索引对象，O(1) 按键查 | **索引（index）**：数据库为快速查找建的数据结构（通常是 B 树） |
| 嵌套对象 `user.posts=[...]` | 关系型数据库**拆成两张表 + 外键**，查询时 JOIN 拼回来 |
| 一份 JSON 随便改结构 | 数据库结构严格，改结构要**迁移（migration）**（周 4 用 Alembic） |
| 同时改两个变量，希望要么都成功 | **事务（transaction）**：一组操作的原子性 |

> 核心心智转变：前端数据结构服务于"当前这次界面渲染"，可以随意、临时、冗余；
> 数据库是系统的**唯一事实来源（source of truth）**，要长期保存、被并发访问、不能出错，所以强调**结构、约束、关系、一致性**。

---

## 3. 核心知识（从零讲）

### 3.1 为什么需要"数据库管理系统"

直接把数据写文件（JSON/txt）的问题：多人并发写会互相覆盖、查找要读全文件很慢、改格式易错、崩溃可能写一半损坏。
**数据库管理系统（DBMS，如 SQLite/PostgreSQL）**帮你解决：持久化、快速查找（索引）、并发控制、事务保证、权限、约束校验。

- **SQLite**：整个库就是一个 `.db` 文件，无需启动服务，适合学习、本地、嵌入式。
- **PostgreSQL**：真正的客户端-服务器数据库（一个独立进程，监听 5432），支持高并发、丰富类型、扩展（以后装 pgvector 存向量）。生产主流。
- 两者都讲 **SQL**（结构化查询语言，操作关系数据库的标准语言），语法九成通用。

### 3.2 表、列、类型、主键、外键

先看"用户"和"文档"的关系：**一个用户拥有多个文档，一个文档只属于一个用户（一对多）**。

```sql
CREATE TABLE users (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,   -- 主键：唯一标识一行
    email       TEXT NOT NULL UNIQUE,                -- NOT NULL 非空；UNIQUE 唯一
    name        TEXT NOT NULL,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE documents (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    title     TEXT NOT NULL,
    content   TEXT NOT NULL DEFAULT '',
    owner_id  INTEGER NOT NULL,
    -- 外键：owner_id 的值必须在 users.id 里存在
    FOREIGN KEY (owner_id) REFERENCES users(id) ON DELETE CASCADE
);
```

逐个讲：
- **主键（PRIMARY KEY）**：每行的唯一身份证，通常用自增整数 id。有了它才能精准定位、被别的表引用。
- **列类型**：`INTEGER`、`TEXT`，Postgres 还有 `VARCHAR(n)`、`TIMESTAMPTZ`、`BOOLEAN`、`JSONB` 等。数据库会**强制类型**（这是"约束"的一种，脏数据进不来）。
- **约束**：`NOT NULL`（不能空）、`UNIQUE`（不能重复，如邮箱）、`DEFAULT`（默认值）、`FOREIGN KEY`（必须引用得到）。
- **外键（FOREIGN KEY）**：`documents.owner_id → users.id`。关系型数据库不靠"在 user 对象里塞 posts 数组"表达关系，而是靠**在多的一方存一方的 id**。
- `ON DELETE CASCADE`：删除用户时，自动删掉他的文档（级联删除）。还有 `RESTRICT`（有文档就不让删用户）等策略，按业务选。

为什么拆两张表而不是在用户行里存一个文档数组/JSON？
- 避免**冗余与不一致**：作者改名只需改 users 一行，不用更新每个文档里的冗余作者信息。
- 方便对"文档"本身查询、加约束、加索引、分页。
- 数据库擅长用 JOIN 把关系拼回来。这就是"规范化（normalization）"的直觉：**每件事实只存一处**。

### 3.3 SQL 四件套：增、查、改、删（在 sqlite3 里亲手敲）

```bash
# 项目里建一个练习库（学习用，别提交 .db）
sqlite3 week3.db
```

**插入 INSERT**
```sql
INSERT INTO users (email, name) VALUES ('a@x.com', '张三');
INSERT INTO users (email, name) VALUES ('b@x.com', '李四');
INSERT INTO documents (title, content, owner_id) VALUES ('第一篇', '正文内容', 1);
INSERT INTO documents (title, content, owner_id) VALUES ('第二篇', '另一篇', 1);
```

**查询 SELECT（最高频）**
```sql
SELECT * FROM users;                          -- 查所有列（开发用，生产少用 *）
SELECT id, email FROM users WHERE name = '张三';
SELECT * FROM documents WHERE owner_id = 1 ORDER BY id DESC LIMIT 10;   -- 最近10篇
SELECT * FROM documents WHERE title LIKE '%第%';                        -- 模糊匹配
```
- `WHERE` 过滤（像 filter），`ORDER BY ... ASC|DESC` 排序，`LIMIT n OFFSET m` 分页（跳过 m 条取 n 条）。
- 分页：第 1 页 `LIMIT 20 OFFSET 0`，第 2 页 `LIMIT 20 OFFSET 20`。

**更新 UPDATE（务必带 WHERE！）**
```sql
UPDATE documents SET title = '改名后的标题' WHERE id = 1;
```
> 不写 WHERE 的 `UPDATE`/`DELETE` 会作用于**全表**，这是真实事故来源。养成先 `SELECT` 确认范围、再改的习惯。

**删除 DELETE**
```sql
DELETE FROM documents WHERE id = 2;
```

### 3.4 JOIN：把两张表拼起来

想查"每篇文档 + 它作者的邮箱"：
```sql
SELECT d.id, d.title, u.email AS owner_email
FROM documents d
JOIN users u ON d.owner_id = u.id;
```
- `documents d` / `users u` 是给表起短别名；`ON` 说明用什么条件关联（外键相等）。
- **INNER JOIN（写 JOIN）**：只返回两边都匹配得上的行。没有 owner 的文档不会出现。
- **LEFT JOIN**：以左表为准，即使右表没匹配也保留左表行（对应字段为 NULL）。比如"列出所有用户，以及他们的文档数（没有文档的用户也要显示 0）"：
```sql
SELECT u.id, u.name, COUNT(d.id) AS doc_count
FROM users u
LEFT JOIN documents d ON d.owner_id = u.id
GROUP BY u.id, u.name;
```

### 3.5 聚合与分组：GROUP BY / COUNT

```sql
SELECT owner_id, COUNT(*) AS n FROM documents GROUP BY owner_id;   -- 每个用户各有几篇
SELECT owner_id, COUNT(*) AS n FROM documents GROUP BY owner_id HAVING n > 1;  -- 多于1篇的
```
- `COUNT/SUM/AVG/MAX/MIN` 是聚合函数，把多行算成一个值。
- `GROUP BY` 按某列分组（像 JS 的 `_.groupBy` 后再 reduce）。
- `WHERE` 在分组**前**过滤行，`HAVING` 在分组**后**过滤组——别混。

### 3.6 索引：为什么查得快，代价是什么

没有索引时，`WHERE email='a@x.com'` 要**逐行扫全表**（full scan），一百万行就要看一百万次。
索引是数据库额外维护的、便于快速查找的数据结构（多为 **B 树**，有序，可二分），类比书后面的"关键词 → 页码"索引：不用翻遍全书，直接定位页码。

```sql
CREATE INDEX idx_documents_owner ON documents(owner_id);
CREATE UNIQUE INDEX idx_users_email ON users(email);   -- UNIQUE 列数据库通常自动建
```
适合建索引：经常用于 `WHERE` 过滤、`JOIN` 关联、`ORDER BY` 排序的列（如外键 owner_id、创建时间）。

代价（没有免费午餐）：
- 占额外磁盘；
- 每次 INSERT/UPDATE/DELETE 都要**同步维护索引**，写入变慢。
所以不是越多越好：读多写少、区分度高的列收益大；性别这种只有几个值的列建索引意义不大。

亲眼看见差别（SQLite/Postgres 都支持）：
```sql
EXPLAIN QUERY PLAN SELECT * FROM documents WHERE owner_id = 1;   -- SQLite
-- Postgres: EXPLAIN ANALYZE SELECT * FROM documents WHERE owner_id = 1;
```
建索引前会看到 `SCAN documents`（全表扫描），建索引后变成 `SEARCH ... USING INDEX`（走索引）。**性能问题用 EXPLAIN 说话，不靠猜。**

> 深分页坑：`LIMIT 20 OFFSET 100000` 仍要先跳过前 10 万行，越深越慢。数据大时用"keyset 分页"（记住上一页最后一个 id，`WHERE id < last_id ORDER BY id DESC LIMIT 20`），这周知道有这回事即可。

### 3.7 事务：一组操作要么全成，要么全败

场景：给用户建文档同时写一条操作日志，不能出现"文档建了、日志没写"的半成品。
```sql
BEGIN;
  INSERT INTO documents (title, owner_id) VALUES ('x', 1);
  INSERT INTO audit_log (action) VALUES ('doc_created');
COMMIT;        -- 全部成功才提交
-- 中途任何一条出错：ROLLBACK;  则这一组全部撤销，数据库回到 BEGIN 前
```
经典 **ACID** 记直觉即可：
- 原子性（Atomicity）：事务内操作是一个整体，不可只做一半。
- 一致性（Consistency）：事务前后数据都满足约束（外键、唯一等）。
- 隔离性（Isolation）：多人并发时，事务之间合理隔离，避免互相读到中间状态。
- 持久性（Durability）：COMMIT 后即使断电也不丢。

> 这也是"后端写错数据是永久的"这句话的来源：数据库严肃对待每次写入，提供事务让你能保证一致性。周 4 用 ORM 时这些仍在，只是被封装了。

### 3.8 用 Docker 起 PostgreSQL（你的第一个 Docker 实操）

Docker 先当"一键起一个隔离好的软件"理解（周 12 系统学）。在项目里放 `compose.yml`：
```yaml
services:
  db:
    image: postgres:16
    environment:
      POSTGRES_USER: copilot
      POSTGRES_PASSWORD: copilot
      POSTGRES_DB: copilot
    ports: ["5432:5432"]
    volumes: ["pgdata:/var/lib/postgresql/data"]
volumes:
  pgdata:
```
```bash
docker compose up -d        # 后台起库
docker compose exec db psql -U copilot -d copilot   # 进入 Postgres 命令行
```
Postgres 里建表写法的主要差异（先认识，ORM 会帮你处理大部分）：
```sql
CREATE TABLE users (
    id         BIGSERIAL PRIMARY KEY,                       -- 自增大整数
    email      VARCHAR(255) NOT NULL UNIQUE,
    name       VARCHAR(100) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- 外键、JOIN、GROUP BY、索引、事务的 SQL 完全一样
```
差异点：类型名（`BIGSERIAL/VARCHAR/TIMESTAMPTZ`）、自增语法、`EXPLAIN ANALYZE` 输出更详细、严格的类型与大小写规则。SQL 思维完全可迁移。

> 如果 Docker 拉镜像很慢，配置国内镜像加速器（Docker Desktop 设置里加 registry mirror），周 12 会再处理。

---

## 4. 练习清单（务必亲手敲，别只看）

用 SQLite：
- [ ] `sqlite3 week3.db` 建 users/documents 两表（含主键、外键、NOT NULL/UNIQUE）
- [ ] 插 3 个用户、每个用户若干文档（共 8-10 篇）
- [ ] 查：某用户全部文档、按时间倒序分页（第 1 页 3 条、第 2 页 3 条）、标题含某关键词
- [ ] 更新一篇标题；删除一篇文档；尝试删除一个有文档的用户（先不加级联，观察外键如何阻止）
- [ ] INNER JOIN 查"文档 + 作者邮箱"；LEFT JOIN 查"每个用户文档数（含 0 篇的）"
- [ ] GROUP BY 统计每人文档数，用 HAVING 筛出 >1 的
- [ ] 故意违反一次 UNIQUE 和外键约束，观察数据库如何拒绝脏数据
- [ ] `EXPLAIN QUERY PLAN` 对比 owner_id 建索引前后的查询计划
- [ ] 用 BEGIN/COMMIT 制造一次成功事务，再在事务中途出错用 ROLLBACK，验证数据没被改一半

用 PostgreSQL：
- [ ] 用 `docker compose up -d` 起库，`psql` 进去，把上面建表/插入/JOIN/索引/EXPLAIN 再跑一遍
- [ ] 记录 SQLite 与 Postgres 你实际遇到的差异到 `WEEK3-NOTES.md`
- [ ] 写一个 `.sql` 文件（如 `sql/week3_practice.sql`）保存你所有练习语句，当成笔记（`.db` 文件别提交）

---

## 5. 常见坑（规则 + 原因）

1. **改/删忘写 WHERE**——全表被更新或删除。原因：没有 WHERE 作用于所有行。先 SELECT 同条件确认范围再执行。
2. **生产用 `SELECT *`**——取了用不到的列，多取大文本列拖慢查询、还可能意外暴露字段。原因：`*` 是全部列。明确列出需要的列。
3. **该拆表却塞一个大 JSON/重复字段**——数据冗余、改名要改多处、容易不一致。原因：违背"一事一地"。用外键表达一对多。
4. **以为加了外键就自动有索引（Postgres 不会自动给外键列建索引）**——按 owner_id 关联/过滤会全表扫。原因：外键是约束，索引是另一回事。外键列通常要手动 `CREATE INDEX`。
5. **在低区分度列/小表上滥建索引**——写入变慢、存储增加却没收益。原因：索引有维护成本。给高频过滤/连接且区分度高的列建。
6. **把 SQLite 的宽松当 Postgres 行为**——SQLite 类型更宽容、并发模型不同。原因：两者实现不同。上线用 Postgres，尽早在 Postgres 上验证。
7. **不理解 NULL**——`=` 不能匹配 NULL（要用 `IS NULL`）；LEFT JOIN 没匹配时是 NULL 而非 0。原因：NULL 表示"未知"，有三值逻辑。聚合用 `COUNT(d.id)` 而非 `COUNT(*)` 才能数出 0。
8. **把多条该原子的更新分散执行不加事务**——中途失败留下脏状态。原因：每条语句独立提交。用 BEGIN/COMMIT 包起来。
9. **OFFSET 深分页**——越翻越慢。原因：数据库仍要计算并跳过前面所有行。大数据用 keyset 分页。
10. **`.db`/数据文件提交进 git 或到处乱放**——二进制难 diff、易泄露真实数据。原因：数据不属于源码。加 .gitignore，结构用 SQL/迁移文件管理。

---

## 6. 自测题（能讲清再进第 4 周）

1. 表、行、列、主键、外键分别是什么？用 users/documents 的一对多举例说明外键存在哪张表。
2. 为什么关系数据库要"拆表"，而不是在用户对象里存文档数组？什么是规范化，解决什么问题？
3. 写出：插入、按条件查询、更新、删除各一条 SQL，并说明 WHERE 的重要性。
4. INNER JOIN 和 LEFT JOIN 的区别？"统计每个用户文档数，没有文档的显示 0"为什么必须用 LEFT JOIN？`COUNT(d.id)` 和 `COUNT(*)` 在这题结果有何不同？
5. WHERE 和 HAVING 的执行时机区别？
6. 索引为什么让查询变快？它的两个代价是什么？什么列适合/不适合建索引？怎么用工具验证它是否生效？
7. LIMIT/OFFSET 分页怎么写？为什么深分页慢？keyset 分页的思路？
8. 事务解决什么问题？BEGIN/COMMIT/ROLLBACK 各做什么？用"转账"或"建文档+写日志"解释原子性。
9. SQLite 和 Postgres 最主要的区别是什么？为什么生产用 Postgres？
10. 为什么说数据库是系统的"唯一事实来源"，这要求你对写数据抱什么态度？

---

## 7. 拓展阅读（不阻塞主线）

- SQLBolt（交互式 SQL 教程，强烈推荐边敲边学）：https://sqlbolt.com/
- PostgreSQL 官方教程：https://www.postgresql.org/docs/16/tutorial.html
- SQLite 命令行文档：https://www.sqlite.org/cli.html
- 《SQL 必知必会》（薄、适合补查询）；范式（1NF/2NF/3NF）概念可后续再深入
- 索引数据结构：B 树 / B+ 树为什么适合数据库（可视化文章很多）
- 事务隔离级别（读已提交/可串行化）——进阶，知道有这层即可

> 下一周：[week4-orm-auth.md](./week4-orm-auth.md) —— 不手写 SQL 字符串了：用 SQLAlchemy ORM 把表变成 Python 对象、用 Alembic 管理表结构版本，并实现真正的注册/登录/JWT/权限，让你的接口第一次有"身份"。
