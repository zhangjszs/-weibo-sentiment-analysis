# AGENTS.md

## 主干交付

- 个人维护默认先 `git fetch origin`，从最新 `origin/main` 开始。已有本地改动或并行工作时，保留现场，必要时用临时 worktree。完成适用验证与 diff 自审后，按完整逻辑组织提交，连同必要的回归测试集中推送。确认本次授权与 GitHub 分支规则允许后，用 `git push origin HEAD:main` 推送。远端前进时先同步并复验受影响部分，再作快进推送。
- 对个人维护，PR 是可选的协作工具，不是交付前置条件；无需等待外部或独立 Reviewer。架构、安全、破坏性变更与迁移仍须明确记录影响、验证和回滚方案。保留适用的编译、测试和安全扫描，不跳过已生效的 GitHub 技术门禁，不强推主干。不得虚构验证结果；未获明确授权不得发版、打 Tag、操作生产或执行不可逆操作。外部贡献仍可通过 PR；无主干权限时不得绕过分支保护。
- 优先复用现有实现、测试与工具，从最小可验证的改动入手。缺陷修复补能捕获原问题的回归测试。能由现有门禁捕获的工程约束优先落在测试或静态检查中。
- 仅为需要跨会话跟踪的缺陷、需求或决策开 Issue。处理工单时才加载 [Issue 约定](docs/agents/issue-tracker.md) 和 [标签映射](docs/agents/triage-labels.md)。对已有工单或 PR 集中记录关键决定、阻塞和交付证据。
- 恢复长期或多 Agent 工作时，先对照最新主干和实时 Issue，再按需查 [路线图](.agent/PLAN.md)、[既有决定](.agent/DECISIONS.md) 或 [交接](.agent/HANDOFF.md)。若工单已有恢复信息，直接复用。需要另行交接时，记下提交、验证、阻塞和下一步。普通任务以提交和交付说明为记录。

## 项目契约

- Flask 与 Vue 分别在 `src/` 和 `frontend/`，各自管理依赖。后端用 `python run.py` 或 Gunicorn 的 `run:app` 启动。`run.py` 注入 `src` 的导入路径，`src/app.py` 导入时保持无引导和预热副作用。改启动流程时查 [ADR 0001](docs/adr/0001-explicit-app-factory.md)。
- 路由蓝图在 `src/views/`。业务 API 走 `/api/*`，账号接口沿用 `/user/*`，认证走现有 JWT（Bearer 或 Cookie）。兼容路径 `/getAllData/*` 先鉴权，再以 307 转向 `/api/*`。改 URL、认证或响应包络时查 [API 契约](docs/API.md) 和 [ADR 0002](docs/adr/0002-api-prefix-and-auth-unification.md)。直接编辑 API 文档，重跑 `scripts/append_api.py` 会追加重复章节。
- Schema 变更同步 ORM 与 `alembic/` 迁移，检查空库与既有库的升级路径。`docs/database/` 的 SQL 是冻结归档。改数据库时查 [ADR 0003](docs/adr/0003-schema-single-truth-alembic.md) 和 [迁移说明](docs/database/README.md)。
- `src/config/settings.py` 加载 `.env`，支持的配置见 `.env.example`。生产和 staging 均要求显式设置不同的 `SECRET_KEY` 与 `JWT_SECRET_KEY`，并设置 `ALLOWED_ORIGINS` 和 `ADMIN_USERS`。涉及采集、日志或导出时遵循 [数据治理](docs/DATA_GOVERNANCE.md)。测试数据、提交与交付证据均使用脱敏内容或占位凭据。
- 改页面、图表或数据流时查 [前端分层 ADR](docs/adr/0004-frontend-layering.md)。改 TypeScript 纳入范围或请求层时查 [迁移约定](docs/FRONTEND_TS_MIGRATION.md)。改 Rust 加速核或桥接时查 [FFI 与 fallback 契约](docs/adr/0005-rust-accelerator-scope.md)。涉及领域术语或跨模块设计时查 [领域文档索引](docs/agents/domain.md)。

## 按改动范围验证

| 改动范围 | 本地验证 |
| --- | --- |
| 纯文档 | `git diff --check`、`python3 scripts/check_documented_paths.py`，并核对改动涉及的链接、命令和契约。 |
| 后端 | 在根目录运行 `python -m ruff check src tests scripts` 和 `python -m pytest -m "unit or api"`。该测试层须独立于 MySQL、Redis 和真实服务。默认测试库为内存 SQLite，Celery 在 fixture 中同步执行。 |
| 前端 | 在 `frontend/` 使用 `npm ci` 安装锁定依赖，运行 `npm run lint`、`npm run format:check`、`npm run test:run`、`npm run build` 和 `npm run check:bundle`。改动涉及 TypeScript 时加跑 `npm run typecheck`。 |
| Schema、异步或基础设施 | 复用 CI 的 MySQL、Redis 与迁移配置运行 `python -m pytest -m integration`，并按改动验证受影响的服务入口。外部测试用 `python -m pytest -m external`，按用例准备经授权的 Redis、微博 Cookie 或远程 NLP 服务。 |
| Rust 或 Python 桥接 | 复用 `rust-core` 检查，并跑原生与 Python fallback 契约测试。原生测试须确认实际走了原生路径。 |

- 本地启动、环境和 PowerShell 快速门禁见 [开发指南](docs/DEVELOPMENT.md)。改容器、辅助服务或部署时查 [部署指南](docs/DEPLOYMENT.md)。本机工具或浏览器测试前置有疑问时，可参考 [.agent 环境记录](.agent/ENV.md) 并实测。无 marker 的 pytest 会选中全部测试层。
- CI 实际门禁和触发条件以 `.github/workflows/` 为准。适用门禁失败时先修复，缺验证环境时用现有测试环境或 CI 补齐证据。推送后按提交 SHA 检查适用结果。交付时说明实际改动和本地验证，分别报告相关的 CI、部署与运行验收状态，标明失败、未验证项和阻塞。
