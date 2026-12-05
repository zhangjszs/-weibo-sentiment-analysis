# 📏 编码规范 (Coding Standards)

本文档定义项目的代码风格与工具链配置。工具参数以 `pyproject.toml`、`.pre-commit-config.yaml` 和 `frontend/eslint.config.js` 为唯一权威来源；目录结构见 [架构说明](ARCHITECTURE.md)。

## 🛠️ 工具链

| 工具 | 用途 | 配置文件 |
|------|------|----------|
| Black | Python 格式化（line-length 88） | `pyproject.toml` |
| isort | Python 导入排序（profile=black） | `pyproject.toml` |
| Ruff | Python 静态检查（含 `src/`、`tests/`、`scripts/`） | `pyproject.toml` |
| ESLint + Prettier | 前端检查与格式化 | `frontend/eslint.config.js`、`frontend/.prettierrc.json` |
| pre-commit | 提交前钩子 | `.pre-commit-config.yaml` |

```bash
pip install -r requirements/requirements-dev.txt
pre-commit install
```

## 🐍 Python 规范

- 命名：变量/函数 `snake_case`，类 `PascalCase`，常量 `UPPER_CASE`，私有成员前导 `_`。
- 导入顺序由 `isort` / `ruff`（规则 `I`）自动保证，新文件无需手写 Python 2 风格的 `# -*- coding: utf-8 -*-` 或样板作者头。
- 公共函数与服务方法使用简洁的 Google 风格 docstring 说明参数、返回值与主要异常。

## 🔧 常用检查命令

```bash
# Python 格式化与静态检查
black src/ tests/ scripts/
isort src/ tests/ scripts/
python -m ruff check src tests scripts

# 前端检查
cd frontend && npm run lint && npm run format:check
```

提交格式与交付流程见 [贡献指南](CONTRIBUTING.md)；本地启动与测试门禁见 [开发指南](DEVELOPMENT.md)。
