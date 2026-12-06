# AGENTS.md

## 交付与安全边界

- 先 `git fetch origin`，基于最新 `origin/main` 开发；已有本地改动或并行工作时使用独立分支/worktree，不破坏现场。
- 个人维护通过适用本地门禁与 diff 自审后可快进推送 `origin/main`（`git push origin HEAD:main`）；PR 为可选协作工具，无主干权限时不得绕过分支保护。禁止强推主干、虚构验证、越权发版/打 Tag 或操作生产。
- 最小必要改动 + 回归测试；能由测试/Lint/脚本捕获的约束优先代码化。仅跨会话追踪的事项开 Issue（按需读 [Issue 约定](docs/agents/issue-tracker.md) 与 [标签映射](docs/agents/triage-labels.md)）；恢复多 Agent 会话时先看最新 `main` 与实时 Issue，再按需查 [路线图](.agent/PLAN.md)、[决策](.agent/DECISIONS.md) 或 [交接](.agent/HANDOFF.md)。

## 项目契约

- **双服务结构**：Flask 后端（`src/`，入口 `run.py` / `run:app`）+ Vue 前端（`frontend/`），各自管理依赖。`src/app.py` 导入期无引导/预热副作用（[ADR 0001](docs/adr/0001-explicit-app-factory.md)）。
- **API 与认证**：蓝图在 `src/views/`；业务 API 走 `/api/*`，账号沿用 `/user/*`，兼容 `/getAllData/*` 先鉴权后 307 重定向；统一 JWT（Bearer/Cookie）（[API 契约](docs/API.md)、[ADR 0002](docs/adr/0002-api-prefix-and-auth-unification.md)）。
- **数据库**：Schema 以 `alembic/` 为唯一真相源，变更同步 ORM 与空库/旧库升级路径；`docs/database/*.sql` 冻结归档（[ADR 0003](docs/adr/0003-schema-single-truth-alembic.md)、[迁移说明](docs/database/README.md)）。
- **配置与数据治理**：配置定义见 `.env.example` 与 `src/config/settings.py`（生产/staging 必填项由 `Config.validate()` 强制校验）；采集、日志与导出遵循 [数据治理](docs/DATA_GOVERNANCE.md)，测试与交付证据使用脱敏/占位凭据。
- **专项边界**：前端分层见 [ADR 0004](docs/adr/0004-frontend-layering.md)；TS 迁移见 [迁移约定](docs/FRONTEND_TS_MIGRATION.md)；Rust 加速核与 fallback 见 [ADR 0005](docs/adr/0005-rust-accelerator-scope.md)；领域术语见 [领域索引](docs/agents/domain.md)。

## 按改动范围验证

| 改动范围 | 本地验证 |
| --- | --- |
| 纯文档 | `git diff --check`、`python scripts/check_documented_paths.py` |
| 后端 | `python -m ruff check src tests scripts`、`python -m pytest -m "unit or api"`（独立于 MySQL/Redis；默认内存 SQLite + 同步 Celery） |
| 前端 | `cd frontend && npm ci && npm run lint && npm run format:check && npm run test:run && npm run build && npm run check:bundle`（涉及 TS 加 `npm run typecheck`） |
| Schema / 异步 / 基础设施 | 复用 CI MySQL/Redis 跑 `pytest -m integration`；外部用例用 `pytest -m external` |
| Rust / Python 桥接 | 复用 `rust-core` 检查，并验证原生路径与 Python fallback 契约测试 |

- 本地启动与快速门禁见 [开发指南](docs/DEVELOPMENT.md)；容器部署见 [部署指南](docs/DEPLOYMENT.md)；本机环境备忘见 [.agent/ENV.md](.agent/ENV.md)。
- CI 实际门禁以 `.github/workflows/` 为准；推送后按提交 SHA 核对结果，交付时如实区分本地验证、CI、未验证项与阻塞。
