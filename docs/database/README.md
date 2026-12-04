# 数据库 SQL 归档（已冻结）

> 状态：已归档，只读参考 — **不再是建表真相源**

## 归档原因

`database/*.sql`（7 文件）与 `alembic/versions/*`（迁移数量以目录实际内容为准）长期双真相并存，建表来源不清，易导致 ORM ↔ SQL ↔ 迁移不一致。

- ADR：`docs/adr/0003-schema-single-truth-alembic.md`
- 计划：`docs/plans/2026-08-21-abc-unification.md`（C1）

决定以 **Alembic 为唯一真相源**；原 `database/*.sql` 于 `2026-08-21` 归档至 `docs/database/`，仅作 **离线种子 / 审计 / 回溯对照**。

## 当前真相源

- 建表 / 变更唯一路径：`alembic upgrade head`（`alembic/env.py` 读取 `src/database.py:Base.metadata` 与 `Config.get_database_url()`）
- 应用侧 `src/database.py:init_db()` 仅调用 `Base.metadata.create_all(bind=get_engine())`，**不再直读任何 SQL 文件**
- 测试 / CI：`TEST_DATABASE_URL=sqlite:///:memory:` + `Base.metadata.create_all()`；集成环境执行 `alembic upgrade head`

## 冻结策略

- 本目录下 7 个文件已 **冻结**，不再接受 DDL 变更：

  ```
  article.sql
  comments.sql
  database_indexes.sql
  init_database.sql
  new.sql
  optimize_indexes.sql
  user.sql
  ```

- 如需对照：以 Alembic 迁移为准，手写 SQL 仅作差异审计。
- 下一步（C2）：新增一次性迁移 `align_legacy_sql` 对齐两边差异（索引、字段类型等，含 `database_indexes.sql` 等）后，视同冻结完成；通过 `sqlite:///:memory:` 与 MySQL 双环境验证 `alembic upgrade head` 可重放。
- **后续变更规则：只走迁移** — 新建 `alembic revision --autogenerate -m "..."` 并补充幂等逻辑（已上线库 `information_schema` 检查），禁止再改归档 SQL。

## 迁移指南

- 本地空库验证：

  ```bash
  alembic upgrade head          # 或 python -c "from database import Base, get_engine; Base.metadata.create_all(get_engine())"
  ```

- Docker 空卷先用 `init_database.sql` 创建兼容基础表，不写入账户；旧 SQL 的 `user.create_time` 是 DATE，且缺少 `idx_comments_len`、`idx_created_likes`、`idx_article_content` 三个 article 索引。必须按[首次部署流程](../DEPLOYMENT.md#容器化编排全栈)执行 `alembic upgrade head` 后才启动业务服务。`451ad37a1950`、`c2a1b2c3d4e5` 补充索引，`20261129c166` 对齐 MySQL 时间类型 DATETIME，保留原有 NULL 和默认值；历史 DATE 无法恢复丢失的时分秒。既有卷先备份并在授权窗口迁移，不自动降级为 DATE。
- 管理员权限来自 `ADMIN_USERS` 配置；归档 SQL 的 `user.is_admin` 列不参与鉴权。管理员通过运维终端创建，不根据该列判断权限。

- 归档 SQL 的离线使用（可选）：

  ```bash
  mysql -u root -p wb < docs/database/init_database.sql
  ```

  仅用于离线审计/演示种子；正式建表请走 Alembic。

## 验收

- `grep -r "database/.*\.sql\|init_database.sql" src` 0 命中（本 README 属 `docs/` 例外）
- `pytest -m "unit or api" -q` 绿
- `alembic upgrade head` 在兼容初始化后的 MySQL 空卷可重放；`alembic current` 对照 `alembic heads`。
- 在同一 MySQL 业务库内只读核对下列查询，预期第一条为 `datetime`，第二条应显示三个 BTREE 索引：`commentsLen` 单列、`(created_at, likeNum)` 复合、`content` 前缀长度 100；仅 `alembic_version` 正确不能替代结构检查。

  ```sql
  SELECT DATA_TYPE FROM information_schema.columns
  WHERE table_schema = DATABASE() AND table_name = 'user' AND column_name = 'create_time';
  SELECT INDEX_NAME, INDEX_TYPE, SEQ_IN_INDEX, COLUMN_NAME, SUB_PART
  FROM information_schema.statistics
  WHERE table_schema = DATABASE() AND table_name = 'article'
    AND INDEX_NAME IN ('idx_comments_len', 'idx_created_likes', 'idx_article_content')
  ORDER BY INDEX_NAME, SEQ_IN_INDEX;
  ```

## 参考

- `alembic.ini` / `alembic/env.py` / `alembic/versions/*`
- `src/database.py`（`init_db`, `Base`, `get_engine`）
