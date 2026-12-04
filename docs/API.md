# 📚 API 文档

本文档描述本项目后端对外 API 的实际接口与响应规范。

## 📖 概述

### Base URL
- `http://localhost:5000`

### 认证方式
- 需要认证的接口同时支持两种方式：

1. `Authorization: Bearer <token>`
2. 登录后由后端设置的 `HttpOnly` 认证 Cookie（默认名：`weibo_access_token`）

- 浏览器前端默认依赖 Cookie 保持登录态，并在页面加载后通过 `/api/session/extend` 换发当前页内存 Bearer Token。

```http
Authorization: Bearer <token>
Content-Type: application/json
```

### 统一响应格式

所有 `/api/*`、`/api/spider/*` 接口（`/getAllData/*` 仅保留 307 重定向兼容，已废弃）返回统一结构：

```json
{
  "code": 200,
  "msg": "success",
  "data": {},
  "timestamp": "2026-02-10T12:00:00+00:00",
  "request_id": "9f3d..."
}
```

- `code`：业务码（与 HTTP 状态码保持一致，如 200/400/401/403/404/409/500，异步提交为 202）
- `msg`：提示信息
- `data`：业务数据（可选）
- `timestamp`：UTC 时间戳
- `request_id`：请求追踪 ID（同时也会写入响应头 `X-Request-Id`）

## 🔐 认证（/api/auth）

### 登录
```http
POST /api/auth/login
```

Body:
```json
{ "username": "test", "password": "pass" }
```

返回（成功）：
```json
{
  "code": 200,
  "msg": "登录成功",
  "data": {
    "token": "<jwt>",
    "user": { "id": 1, "username": "test", "create_time": "2025-01-01", "is_admin": false }
  },
  "timestamp": "..."
}
```

说明：
- 响应同时会写入 `HttpOnly` 认证 Cookie。
- `data.token` 仅用于当前页内存态 Bearer 场景，例如 WebSocket 认证；前端不应持久化保存。

WebSocket 连接重建后需要重新认证并恢复非用户房间订阅；匿名连接不能订阅关键词、全局、系统或用户房间。用户房间仍只允许对应身份。

通知接口的投递结果只描述**当前 worker**：`True` 表示有符合条件的本地订阅连接且已提交给 Socket.IO，不是客户端确认；`False` 表示本 worker 无符合条件的连接，或派发失败。当前无跨 worker 消息队列，不能据此判断用户在其他 worker 是否在线。

### 注册
```http
POST /api/auth/register
```

Body:
```json
{ "username": "test", "password": "pass", "confirmPassword": "pass" }
```

### 当前用户
```http
GET /api/auth/me
```

返回：
- `is_admin`: 是否为管理员（用于前端隐藏/保护管理员入口）

### 登出
```http
POST /api/auth/logout
```

### 会话检查
```http
GET /api/session/check
```

返回：
- `authenticated`: 当前请求是否已认证
- `user`: 来自 JWT 的最小用户信息；未认证时为 `null`

### 会话续期
```http
POST /api/session/extend
```

说明：
- 需要已认证会话
- 返回新的 `data.token`
- 同时刷新 `HttpOnly` 认证 Cookie

## 📊 统计与分析（/api）

### 健康检查
```http
GET /health
```

说明：
- 对外返回最小信息（不包含数据库统计）

### 健康检查（详情，管理员）
```http
GET /api/health/details
```

### 系统概览统计
```http
GET /api/stats/summary
```

### 今日统计
```http
GET /api/stats/today
```

### 文章列表（分页/筛选）
```http
GET /api/articles?page=1&limit=10&keyword=xxx&start_time=2025-01-01&end_time=2025-02-01
```

说明：
- `limit` 最大为 100
- 可选筛选：`type`（文章类型）、`region`（地区，模糊匹配）
- `start_time/end_time` 支持 `YYYY-MM-DD` 或 `YYYY-MM-DD HH:MM:SS`

### 情感分析（支持异步）
```http
POST /api/sentiment/analyze
```

Body:
```json
{ "text": "待分析文本", "mode": "simple", "async": false }
```

异步返回（202）：
```json
{
  "code": 202,
  "msg": "任务已提交",
  "data": { "task_id": "<celery_task_id>", "status": "PENDING", "check_url": "/api/tasks/<id>/status" },
  "timestamp": "..."
}
```

### 查询异步任务状态
```http
GET /api/tasks/<task_id>/status
```

## 🕷️ 爬虫管理（/api 与 /api/spider）

说明：
- 该模块接口需要管理员权限（由 `ADMIN_USERS` 控制）

### 异步：关键词搜索爬虫
```http
POST /api/spider/search
```

Body:
```json
{ "keyword": "关键词", "page_num": 3 }
```

### 异步：评论爬虫
```http
POST /api/spider/comments
```

Body:
```json
{ "article_limit": 50 }
```

### 同步：刷新热门微博（管理员）
```http
POST /api/spider/refresh
```

Body:
```json
{ "page_num": 3 }
```

### 概览（爬虫工作台）
```http
GET /api/spider/overview
```

### 启动后台线程爬取（不依赖 Celery）
```http
POST /api/spider/crawl
```

Body:
```json
{ "type": "hot", "pageNum": 3 }
```

### 状态
```http
GET /api/spider/status
```

### 日志（最近 N 行）
```http
GET /api/spider/logs?lines=200
```

## 🧩 兼容接口（/getAllData）⚠️ 已废弃（Deprecated — 307 重定向，将在 v2.0 移除）

> **废弃声明**：`/getAllData/*` 已收敛至 `/api/*`（见 ADR 0002）。当前仅保留 `307 Temporary Redirect` 至 `/api/*` 的兼容别名（保持路径后缀与查询串不变，307 保持请求方法），将在下一主版本 **v2.0** 移除。请全部迁移至 `/api/*`。
> 对应关系：`/getAllData/<path>` → `/api/<path>`（如 `/getAllData/getHomeData` → `/api/getHomeData`）。
> 前端 `frontend/src/api/stats.js:5-94` 已完成迁移至 `/api/*`；`frontend/vite.config.js:33-34` 中 `/getAllData` 代理已移除（仅保留后端 `src/app.py:302-327` 的 307 别名作过渡）。
> 旧前缀请求不鉴权，重定向目标 `/api/*` 按 JWT 单轨鉴权（行为一致）。

旧路由仅通过 307 跳转，请直接使用 `/api/*`（以下为废弃映射，仅作兼容参考）：
- `GET /getAllData/getHomeData` → `GET /api/getHomeData` (307)
- `GET /getAllData/getArticleData` → `GET /api/getArticleData` (307)
- `GET /getAllData/getCommentData` → `GET /api/getCommentData` (307)
- `GET /getAllData/getIPData` → `GET /api/getIPData` (307)
- `GET /getAllData/getYuqingData` → `GET /api/getYuqingData` (307)
- `GET /getAllData/getContentCloudData` → `GET /api/getContentCloudData` (307)
- `GET /getAllData/getTableData` → `GET /api/getTableData` (307)
- `POST /getAllData/clearCache` → `POST /api/clearCache` (307)

## 🔔 预警管理（/api/alert）

### 获取预警规则列表
```http
GET /api/alert/rules
```

### 创建预警规则
```http
POST /api/alert/rules
```

说明：
- 需要管理员权限

Body:
```json
{
  "id": "custom_rule_1",
  "name": "自定义预警规则",
  "alert_type": "custom",
  "level": "warning",
  "conditions": {},
  "cooldown_minutes": 30
}
```

### 更新预警规则
```http
PUT /api/alert/rules/<id>
```

Body:
```json
{
  "name": "更新后的规则名",
  "enabled": true,
  "conditions": {},
  "cooldown_minutes": 30,
  "level": "warning"
}
```

### 删除预警规则
```http
DELETE /api/alert/rules/<id>
```

说明：
- 需要管理员权限

### 切换预警规则启用状态
```http
POST /api/alert/rules/<id>/toggle
```

说明：
- 需要管理员权限

### 获取预警历史
```http
GET /api/alert/history?limit=50&level=warning&unread_only=false
```

参数：
- `limit`: 返回数量（默认50，最大200）
- `level`: 按级别筛选（可选）
- `unread_only`: 仅返回未读（默认false）

### 获取预警统计
```http
GET /api/alert/stats
```

### 获取未读预警数量
```http
GET /api/alert/unread-count
```

### 标记预警已读
```http
POST /api/alert/<id>/read
```

### 标记所有预警已读
```http
POST /api/alert/read-all
```

说明：
- 需要管理员权限

### 测试预警功能
```http
POST /api/alert/test
```

Body:
```json
{
  "type": "info",
  "message": "这是一条测试预警"
}
```

说明：
- 需要管理员权限

### 评估数据触发预警
```http
POST /api/alert/evaluate
```

Body:
```json
{
  "type": "volume_spike",
  "current_count": 100,
  "baseline_count": 20,
  "time_window": 60
}
```

## 📄 报告生成（/api/report）

### 生成报告
```http
POST /api/report/generate
```

Body:
```json
{
  "format": "pdf",
  "title": "舆情分析报告",
  "template": "standard",
  "sections": ["summary", "sentiment", "topics"],
  "data": {}
}
```

### 生成所有格式报告
```http
POST /api/report/generate-all
```

Body:
```json
{
  "title": "舆情分析报告",
  "data": {}
}
```

### 下载报告文件
```http
GET /api/report/download/<filename>
```

### 预览报告文件
```http
GET /api/report/preview/<filename>
```

### 获取报告模板列表
```http
GET /api/report/templates
```

### 获取演示数据
```http
GET /api/report/demo-data
```

### 获取报告数据
```http
GET /api/report/data
GET /api/report/data?demo=true
```

说明：
- 默认返回真实聚合结果
- 仅在显式 `demo=true` 时返回演示数据
- 若真实数据查询失败，接口返回空结构与 `data_source=real_error`，不会静默回退为 demo

## 🌐 传播路径分析（/api/propagation）

### 分析文章传播路径
```http
GET /api/propagation/analyze/<article_id>?demo=true&count=100
```

参数：
- `demo`: 使用演示数据（默认false，仅显式开启时生效）
- `count`: 节点数量（默认100）

说明：
- 默认模式下若缺少真实传播数据，接口返回 `404`

### 获取传播图数据
```http
GET /api/propagation/graph/<article_id>?demo=true&count=80
```

### 获取KOL影响力分析
```http
GET /api/propagation/kol/<article_id>?demo=true
```

### 获取传播时间线
```http
GET /api/propagation/timeline/<article_id>?interval=60
```

参数：
- `interval`: 时间间隔（分钟，默认60）

### 获取传播深度分布
```http
GET /api/propagation/depth/<article_id>
```

### 对比多条传播路径
```http
POST /api/propagation/compare
```

Body:
```json
{
  "article_ids": ["article_1", "article_2", "article_3"]
}
```

## 🖥️ 多平台数据（/api/platform）

### 获取平台列表
```http
GET /api/platform/list
```

### 获取指定平台数据
```http
GET /api/platform/data/<platform>?page=1&page_size=20&demo=true
```

参数：
- `page`: 页码（默认1）
- `page_size`: 每页数量（默认20，最大100）
- `demo`: 使用演示数据（默认false，仅显式开启时生效）

说明：
- 默认模式下若没有真实数据，接口返回空列表和真实数据源状态，不再静默回退 demo

### 获取所有平台汇总数据
```http
GET /api/platform/all?platforms=weibo,wechat,douyin,zhihu&page_size=10
```

### 获取平台统计数据
```http
GET /api/platform/stats/<platform>
```

说明：
- `<platform>` 可以是具体平台ID或 `all`

### 对比多个平台数据
```http
POST /api/platform/compare
```

Body:
```json
{
  "platforms": ["weibo", "wechat", "douyin"]
}
```
