# 🛠️ 开发指南 (Development Guide)

> **最后更新**: 2026-08-03

本文档为开发者提供当前项目状态的完整开发环境搭建、代码规范、测试和部署指南。

## 📋 目录

- [质量门禁](#-质量门禁-quality-gate)
- [开发环境搭建](#-开发环境搭建)
- [启动服务](#-启动服务)
- [测试分层](#-测试分层)
- [代码规范](#-代码规范)
- [项目结构](#-项目结构)
- [常见问题](#-常见问题)

---

## 🛡️ 质量门禁 (Quality Gate)

推送前按 [AGENTS.md](../AGENTS.md) 选择并通过适用的本地门禁。PowerShell 脚本可一次运行后端和前端快速检查：

```powershell
pwsh -NoProfile -File scripts/verify_project.ps1
```

该脚本按顺序执行：

1. `python -m ruff check src tests scripts` — 静态检查
2. `python -m pytest -m "unit or api" -q --maxfail=1` — 后端快速测试
3. `npm run lint` — 前端 lint
4. `npm run test:run` — 前端单元测试
5. `npm run build` — 前端构建

任一步骤失败立即退出，返回原始退出码。前端格式、构建体积和 TypeScript 检查按改动范围补跑，集成与 Rust 检查见对应 CI 作业。

### 跳过前端或后端

```powershell
pwsh -NoProfile -File scripts/verify_project.ps1 -BackendOnly   # 只检查后端
pwsh -NoProfile -File scripts/verify_project.ps1 -FrontendOnly  # 只检查前端
```

### 健康检查端点

- `GET /health` — Liveness 探针，纯进程存活检查，**无 I/O**，始终返回 `{"status": "ok"}`
- `GET /ready` — Readiness 探针，检查数据库 / Redis（带超时），返回 200 或 503

```bash
# 独立健康检查脚本（用于部署后验证）
python scripts/healthcheck.py
python scripts/healthcheck.py -b http://localhost:5000
```

---

## 🚀 开发环境搭建

### 环境要求

- **Python** 使用 3.11 或更高版本，复现 CI 用 3.11。
- **Node.js** 使用 20 或更高版本，复现 CI 用 20。本地 mise 版本见 `mise.toml`。
- **MySQL**: 8.0+（可选，单元测试使用 SQLite）
- **Git**: 2.0+

### 1. 克隆并初始化

```bash
git clone https://github.com/zhangjszs/-weibo-sentiment-analysis.git weibo-sentiment-analysis
cd weibo-sentiment-analysis
```

### 2. 创建虚拟环境并安装依赖

```bash
# 创建/使用 .venv
python -m venv .venv
source .venv/bin/activate           # Linux/macOS
# 或使用 .venv\Scripts\Activate.ps1  # PowerShell

# 与 CI 一样先安装 ML 依赖，使用 CPU 版 PyTorch
python -m pip install -r requirements/requirements-ml.txt --extra-index-url https://download.pytorch.org/whl/cpu
python -m pip install -r requirements/requirements.txt -r requirements/requirements-dev.txt
```

### 3. 环境变量

复制 `.env.example` 为 `.env`，按需修改：

```
FLASK_ENV=development
DB_HOST=localhost
DB_PORT=3306
DB_USER=root
DB_PASSWORD=root
DB_NAME=weibo_analysis
```

> `unit + api` 测试默认使用内存 SQLite，无需 MySQL 或 Redis。按 CI 口径运行集成测试时，用 `TEST_DATABASE_URL` 指向专用 MySQL 测试库，并启动 Redis。

### 4. 前端依赖

```powershell
cd frontend
npm ci
cd ..
```

---

## ▶️ 启动服务

### 方式 A：开发模式（前后端分离）

**终端 1 — 后端：**

```powershell
python run.py
# Flask 运行在 http://localhost:5000
```

**终端 2 — 前端：**

```powershell
cd frontend
npm run dev
# Vite 运行在 http://localhost:3000
```

### 方式 B：一键启动

```powershell
scripts\start.bat
```

> 自动同时拉起 Flask 后端（5000 端口）和 Vite 前端（3000 端口）。
> 停止：`scripts\start.bat stop`

### 方式 C：Docker Compose

```powershell
docker compose up -d
```

> 需要 Docker Desktop。完整部署参考 `docs/DEPLOYMENT.md`。

---

## 🧪 测试分层

| Marker | 含义 | 快速门禁 | 需要的外部服务 |
|--------|------|----------|---------------|
| `unit` | 纯逻辑，无外部服务 | ✅ 运行 | 无 |
| `api` | Flask client 测试 | ✅ 运行 | 无 |
| `integration` | 数据库集成测试 | ❌ 跳过 | SQLite / MySQL |
| `external` | 外部服务测试 | ❌ 跳过 | Redis / 微博 Cookie / 远程 NLP |
| `slow` | 性能/压力测试（>2s） | ❌ 跳过 | 无（但耗时） |

### 常用命令

```powershell
# 门禁测试（单元 + API）
pytest -m "unit or api"

# 查看最慢的 20 个测试
pytest -m "unit or api" --durations=20

# 集成测试（按 CI 口径准备 MySQL 和 Redis）
pytest -m integration

# 全部测试（包含需要外部服务的）
pytest

# 单个测试文件
pytest tests/test_project_health.py -v

# 带覆盖率
pytest -m "unit or api" --cov=src --cov-report=term-missing
```

### 测试架构

- `tests/conftest.py` — 全局 fixtures（`app`、`client`、`authed_client`）
- `tests/factories.py` — 测试数据工厂（文章、评论、用户等）
- 所有测试使用 `pytest`，不使用 `unittest`
- 单元测试不依赖 MySQL/Redis，使用 `monkeypatch` 隔离外部服务

---

## 📏 代码规范

Python 格式与静态检查见[编码规范](CODING_STANDARDS.md)，提交流程见[贡献指南](CONTRIBUTING.md)。

---

## 🏗️ 项目结构

```
微博舆情分析/
├── run.py                  # Flask 应用入口
├── src/                    # 后端源代码
│   ├── app.py              # 应用工厂
│   ├── database.py         # 数据库连接（SQLAlchemy）
│   ├── config/             # 配置（settings.py）
│   ├── models/             # ORM 数据模型
│   ├── repositories/       # 数据访问层
│   ├── services/           # 业务逻辑层
│   ├── views/              # API 路由
│   ├── utils/              # 工具函数
│   ├── spider/             # 微博爬虫模块
│   ├── tasks/              # Celery 异步任务
│   └── model/              # 情感分析模型（离线实验用）
├── frontend/               # Vue 3 + Vite 前端
│   ├── src/
│   │   ├── views/          # 页面组件
│   │   ├── components/     # 公共组件
│   │   ├── api/            # API 调用层
│   │   └── router/         # 路由配置
│   └── tests/              # 前端测试
├── tests/                  # 后端测试
├── scripts/                # 工具脚本
├── requirements/           # Python 依赖
├── alembic/                # Schema 迁移
└── docs/                   # 文档
    └── database/           # 冻结 SQL 归档
```

---

## 🔍 常见问题

### 启动时 MySQL 连接失败

`pytest -m "unit or api"` 默认使用内存 SQLite。若测试误连 MySQL，先检查 shell 或 `.env` 是否设置了 `TEST_DATABASE_URL`。若应用启动或集成测试连接失败，检查目标数据库服务与连接配置。

### .venv 中没有 pip

```powershell
python -m ensurepip --upgrade
```

### `npm ci` 失败

先检查 Node 版本、registry 可达性和 `package.json` 与锁文件是否匹配。需要改动依赖时，在 `frontend/` 更新锁文件并重新执行 `npm ci` 验证。

### Windows Store Python 拦截

确保 PowerShell 中 `python` 指向正确的解释器，或使用 `.venv/Scripts/python.exe`。`scripts/verify_project.ps1` 会自动检测 `.venv`。

---

## 📚 更多文档

- `docs/PRODUCT_SCOPE.md` — 产品能力边界
- `docs/USER_FLOWS.md` — 用户任务和验收标准
- `docs/API.md` — API 接口文档
- `docs/ARCHITECTURE.md` — 系统架构
- `docs/DEPLOYMENT.md` — 部署指南
