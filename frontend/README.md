# 前端开发说明（`frontend/`）

本目录为微博舆情分析系统的 Vue 3 前端应用（Element Plus + ECharts + Pinia + Vue Router + Vite 7 + Vitest）。完整联调、环境变量与后端启动步骤见 [开发指南](../docs/DEVELOPMENT.md)。

## 环境要求

- Node.js >= 20（项目使用 `npm` 与锁文件 `package-lock.json`）

## 常用命令

```bash
cd frontend
npm ci                  # 按锁文件安装依赖
npm run dev             # 启动开发服务器（http://localhost:3000，代理 /api 至后端 5000）
npm run lint            # ESLint（--max-warnings 0）
npm run format:check    # Prettier 格式检查
npm run typecheck       # TypeScript 严格检查（涵盖 tsconfig.json include 列表）
npm run test:run        # 运行全部 Vitest 单元测试
npm run build           # 生产构建
npm run check:bundle    # 校验首屏构建体积预算
```

## 认证说明

- 登录后后端写入 `HttpOnly` 认证 Cookie；前端不再把 JWT 持久化到 `localStorage`，刷新后经 Cookie 会话恢复登录态。
- 内存 Bearer Token 仅用于需要显式令牌的场景（如 WebSocket 认证）。

## 分层与迁移约定

- 组件、Composable、Store、API 分层约束见 [ADR 0004](../docs/adr/0004-frontend-layering.md)。
- TypeScript 渐进迁移范围与门禁见 [前端 TS 迁移说明](../docs/FRONTEND_TS_MIGRATION.md)。
