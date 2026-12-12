# 🚀 部署指南 (Deployment Guide)

本文档提供完整的项目部署和运行指南，包括开发环境和生产环境的部署方法。

## 📋 目录

- [快速开始](#快速开始)
- [环境要求](#环境要求)
- [数据库配置](#数据库配置)
- [依赖安装](#依赖安装)
- [爬虫配置](#爬虫配置)
- [应用启动](#应用启动)
- [生产部署](#生产部署)
- [Redis 依赖与降级行为](#redis-依赖与降级行为)
- [故障排除](#故障排除)

## ⚡ 快速开始 (本地开发)

### 推荐环境 (Windows) 使用 `scripts/start.bat` 一键部署

这是目前系统最推荐的无缝拉起体验方式（本地默认**无需配置 Redis 和 Celery**）。

```powershell
# 1. 准备环境参数
# 复制 .env.example 为 .env，并配置好内网/本地数据库的相关参数和密码
cp .env.example .env

# 2. 从项目根目录直接启动一键脚本
.\scripts\start.bat
```
这将在独立窗口分别拉起 Flask和Vite，当你开发完毕时，使用 `.\scripts\start.bat stop` 安全停止所有服务。

### 手动部署 (跨平台 Linux/macOS)

```bash
# 1. 环境准备
python -m venv venv
source venv/bin/activate  # Linux/Mac

# 2. 安装依赖
pip install -r requirements/requirements.txt

# 3. 数据库初始化（Alembic 单一真相，见 docs/database/README.md）
# 在已创建的空库中加载无账户的兼容基础表，再应用迁移
mysql -u root -p wb < docs/database/init_database.sql
alembic upgrade head

# 4. 配置环境变量
cp .env.example .env
# 编辑 .env，至少配置：SECRET_KEY / JWT_SECRET_KEY / DB_*

# 5. 分别启动应用
python run.py  # 后端
# 在新终端中：cd frontend && npm ci && npm run dev  # 前端（无 pnpm-lock，必须用 npm）
```

### 容器化编排（全栈）

项目根目录提供 `docker-compose.yml`，默认拉起以下服务：
- `mysql`（业务数据库）
- `redis`（任务队列/结果后端）
- `web`（Flask 后端，默认仅将 `5000` 绑定到宿主机回环地址）
- `frontend`（Nginx 前端，端口 `3000`）
- `spider-api`、`spider-worker`（Spider API 在容器网络监听 `8090`）
- `nlp-api`、`nlp-worker`（NLP API 在容器网络监听 `8091`）

启动前把 `.env.example` 复制为 `.env`，为 `SECRET_KEY`、`JWT_SECRET_KEY`、`SPIDER_SERVICE_TOKEN` 、`NLP_SERVICE_TOKEN`、`MYSQL_ROOT_PASSWORD`、`MYSQL_PASSWORD` 和 `REDIS_PASSWORD` 分别生成随机值。每项可单独运行 `python -c "import secrets; print(secrets.token_hex(32))"`。两把签名密钥必须不同。更换旧 JWT 密钥后，用户需重新登录。

首次空卷启动（Docker Compose v2，支持 `--wait`）：

逐条执行下列命令；任何一步失败立即停止，不启动后续业务服务。旧初始化 SQL 仅提供兼容基础表，不能替代迁移链。

```bash
docker compose up -d --wait mysql redis
docker compose build web
docker compose run --rm --no-deps web alembic upgrade head
docker compose up -d --build
```

迁移命令使用 web 服务的同一数据库配置，不启动 Gunicorn 或 Celery。使用 `docker compose run --rm --no-deps web alembic current` 与 `docker compose run --rm --no-deps web alembic heads` 对照版本，并按照[数据库验收](database/README.md#验收)检查字段与索引。已有卷必须先备份和确认迁移窗口，本节不授权在生产执行 DDL。

停止：
```bash
docker compose down
```

如需宿主机直连，使用 [README 中的本地回环地址覆盖配置](../README.md#宿主机联调辅助-api)。新卷通过无账户的初始化 SQL 创建基础表，首个管理员通过 [终端创建流程](../README.md#5-创建首个账号) 创建。

### 已有 Compose 数据卷升级

MySQL 镜像只在首次初始化空卷时应用环境变量，存量卷不会自动创建新应用账号。**必须在新版 `docker compose up` 之前完成账号迁移**，否则 MySQL 应用账号健康检查将失败，业务服务无法启动。

1. 先备份旧卷和配置，并确认备份可恢复。在维护窗口停止业务写入，保留原 MySQL 容器运行。不要执行 `docker compose down -v`。
2. 基于新版配置准备受保护的 `.env.upgrade`（不要提交到 Git），配置全部必填变量。目标 `MYSQL_USER`、`MYSQL_DATABASE` 和 `MYSQL_PASSWORD` 必须与新版 Compose 一致；使用独立的专用应用账号，确认既有同名账号的归属。以下命令在新版 Compose 文件所在目录、与旧实例相同的 Compose project 中执行，且不能用另一套 shell 环境变量覆盖目标配置。
3. 执行专用迁移脚本。脚本读取目标 Compose 的实际解析值、交互提示当前 root 密码，通过现存容器的本地 Unix socket 登录；只创建/更新目标应用账号并验证与 healthcheck 一致的 TCP 登录。不打印密码、解析后的配置或 SQL 错误原文。不执行 schema 迁移或启动服务。

   ```bash
   python scripts/migrate_compose_mysql_account.py --env-file .env.upgrade --apply
   ```

   脚本使用等价的幂等 SQL（下列为默认库名与用户名示意，密码占位符必须由目标配置替换；优先运行脚本，不要直接执行占位符）：

   ```sql
   CREATE USER IF NOT EXISTS 'weibo'@'%' IDENTIFIED BY '<MYSQL_PASSWORD>';
   ALTER USER 'weibo'@'%' IDENTIFIED BY '<MYSQL_PASSWORD>';
   GRANT ALL PRIVILEGES ON `wb`.* TO 'weibo'@'%';
   ```

   若账号存在其他 Host、角色、全局或其他库权限，脚本拒绝修改，不自动撤销权限。为避免 MySQL GRANT 通配符扩权，脚本仅接受纯字母数字库名（如默认 `wb`）；其他库名需 DBA 单独审计。若实例不可达或任一步失败，停止升级并核查，不能继续启动；MySQL 账号 DDL 可能部分提交，应在人工确认后重试。
   GitHub 的集成检查使用临时 MySQL 8 容器和独立数据卷验证这条路径：预先保留测试数据、创建及重复更新应用账号、检查新密码、以新版健康检查重启并读取原数据。测试不连接生产，也不替代维护窗口中的完整上线验收。

4. 在同一维护窗口独立轮换 root 密码，令实际 `root@localhost` 的密码与目标 `MYSQL_ROOT_PASSWORD` 一致。新版设置 `MYSQL_ROOT_HOST: localhost`，且不暴露数据库宿主机端口，所以必须通过 `docker compose exec` 在容器内连接，不从宿主机远程连接 root。该环境变量不会删除存量卷中旧的远程 root 账号，必须另行审计。交互式操作时禁用客户端历史，先核对 `CURRENT_USER()`，再按 DBA 流程轮换并重新登录验证：

   ```bash
   docker compose --env-file .env.upgrade exec mysql sh -c 'export MYSQL_HISTFILE=/dev/null; exec mysql --protocol=socket -uroot -p'
   ```

5. 在用于启动的同一份配置中显式设置 `ADMIN_USERS`，填写信任且确实存在于旧库中的用户名，拼写和大小写与数据库一致。生产及 staging 缺少该配置时会拒绝启动。此前使用外部反代或其他宿主机服务直连旧端口的，先复核网络拓扑：新版只把 Web 绑定在本机回环地址，MySQL、Redis 与辅助服务留在容器网络，不应通过对公网重新暴露这些端口来绕过。
6. 账号迁移、root 轮换、管理员和网络配置验证通过后，才允许使用同一目标配置启动新版 Compose。数据库结构迁移必须遵循数据库指南并另获授权；不直接重放旧初始化 SQL。空卷不含预置管理员，按本指南使用 `scripts/create_admin.py` 显式创建，而不是启用默认演示账户。

旧版初始化脚本曾写入演示账户。上线前审计这些身份，禁用或更换曾使用公开凭据的账户密码，并仅保留可信管理员。已签发的旧格式 JWT 升级后会失效。

## 🔧 环境要求

### 系统要求
- **操作系统**: Windows 10+ / Ubuntu 18.04+ / macOS 10.15+
- **内存**: 至少 4GB RAM
- **磁盘**: 至少 2GB 可用空间

### 软件要求
- **Python**: 3.11+（开发锁定 3.12，见 `mise.toml`；容器镜像为 3.11，见 `Dockerfile`）
- **MySQL**: 5.7+ (推荐 8.0+)
- **Git**: 2.0+
- **Node.js**: 20+（`frontend/package.json engines` 要求 >=20；开发锁定 22，见 `mise.toml`）

### Python 依赖包
主要依赖包已在 `requirements/requirements.txt` 中列出：
```
Flask==3.1.0
pandas==2.2.3
scikit-learn==1.6.1
jieba==0.42.1
PyMySQL==1.1.1
matplotlib==3.9.2
wordcloud==1.9.3
```

## 🗄️ 数据库配置

### 1. MySQL 安装

#### Windows
```bash
# 使用 Chocolatey 安装
choco install mysql

# 或下载 MSI 安装包
# https://dev.mysql.com/downloads/mysql/
```

#### Ubuntu
```bash
sudo apt update
sudo apt install mysql-server-8.0
sudo mysql_secure_installation
```

#### macOS
```bash
brew install mysql
brew services start mysql
mysql_secure_installation
```

### 2. 数据库初始化

```bash
# 连接到 MySQL
mysql -u root -p

# 创建数据库
CREATE DATABASE wb CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

# 退出 MySQL 后，在项目根目录对空库执行
#   mysql -u root -p wb < docs/database/init_database.sql
#   alembic upgrade head

# 创建用户（可选）
CREATE USER 'weibo_user'@'localhost' IDENTIFIED BY 'your_password';
GRANT ALL PRIVILEGES ON wb.* TO 'weibo_user'@'localhost';
FLUSH PRIVILEGES;
```

### 3. 配置文件修改

项目运行配置统一来自根目录 `.env`，不再通过编辑 `src/utils/query.py` 修改数据库连接。至少需要配置：

```bash
DB_HOST=localhost
DB_PORT=3306
DB_USER=weibo_user
DB_PASSWORD=your_password
DB_NAME=wb
# 将下列两项分别填为独立生成的随机值（每项至少 32 字符）
SECRET_KEY=
JWT_SECRET_KEY=
ALLOWED_ORIGINS=http://localhost:3000,http://127.0.0.1:3000
# production / staging 必须填写可信管理员用户名（逗号分隔），大小写与数据库记录一致
ADMIN_USERS=
```

升级提示：旧默认值 `admin` 已移除，必须显式设置 `ADMIN_USERS`。授权继续使用数据库中已确认可信的精确用户名；不得仅凭大小写或首尾空白等价关系，将既有普通账户提升为管理员。公开注册会拒绝与保留名仅大小写或两端空白不同的名称，但这不赋予任何账户管理员权限。

安全建议：

- 保持 `AUTO_CREATE_DEMO_ADMIN=False`
- 生产环境务必设置 `FLASK_ENV=production`

## 📦 依赖安装

### 虚拟环境创建

```bash
# 创建虚拟环境
python -m venv venv

# 激活虚拟环境
# Windows
venv\Scripts\activate

# Linux/Mac
source venv/bin/activate
```

### 依赖包安装

```bash
# 安装所有依赖
pip install -r requirements/requirements.txt

# 验证安装
pip list | grep -E "(Flask|pandas|scikit-learn|jieba)"
```

### Conda 环境（可选）

```bash
# 创建 Conda 环境
conda create -n weibo_env python=3.10
conda activate weibo_env

# 安装依赖
pip install -r requirements/requirements.txt
```

## 🕷️ 爬虫配置

### Cookie 配置（重要）

1. **获取 Cookie**
   - 打开浏览器访问 https://weibo.com
   - 按 F12 打开开发者工具
   - 切换到 Network 标签
   - 刷新页面，找到任意 weibo.com 请求
   - 复制 Request Headers 中的 Cookie 值

2. **更新配置文件**
   编辑以下文件中的 Cookie：
   - `src/spider/config.py`
   - `spider/improved_config.py`
   - `safe_spider_config.txt`

   ```python
   'Cookie': '你的Cookie字符串'
   ```

### 代理配置（可选）

`SpiderConfigManager.get_working_proxy` 优先使用本地已验证代理列表
（`PROXY_FILE`），未配置时自动直连。免费代理抓取脚本已随代理池功能下线移除。

```bash
# 测试代理
python test_spider_system.py
```

## 🌐 应用启动

### 开发模式启动

```bash
# 1. 配置环境变量
cp .env.example .env
# 编辑 .env，开发环境至少配置：DB_*、SECRET_KEY（可选）、JWT_SECRET_KEY（可选）

# 2. 启动后端
python run.py
```

### 自定义端口启动

```bash
# 通过环境变量或反向代理指定端口；开发直接修改 run.py / 启动命令即可
```

### 后台运行

```bash
# 使用 nohup
nohup python run.py &

# 或使用 screen
screen -S weibo_app
python run.py
# Ctrl+A+D 脱离
```

## 🏭 生产部署

> **注：** 本项目已精简了针对 Redis 和 Celery 的重型架构，所以生产部署相比以往变得非常简单。只要起好一个 WSGI Backend 和一个静态前端网页服务器即可。

### 后端部署 (Gunicorn / uWSGI)

**选项 A: Gunicorn (Linux 推荐)**

```bash
# 安装 Gunicorn
pip install gunicorn

# 启动应用 (-w 4 代表 4 个子进程并发)
# 请确保生产环境的 .env 里已经修改了复杂的 SECRET_KEY 与数据库生产机密
# 入口为 run:app（run.py），src/app.py 只有 create_app 工厂
gunicorn -w 4 -b 0.0.0.0:5000 "run:app"
```

### 前端 Nginx（SPA 路由回退）

如果前端使用 Nginx 托管构建产物，需要开启 `try_files ... /index.html`，否则用户在生产环境直接访问 `/home` 等路由会出现 404。

本项目已在 `frontend/nginx.conf` 中配置：

```nginx
location / {
  try_files $uri $uri/ /index.html;
}
```

并对 `/api`、`/getAllData` 做反向代理到后端服务，避免跨域与直连后端端口。

### 使用 uWSGI

```bash
# 安装 uWSGI
pip install uwsgi

# 创建配置文件 uwsgi.ini
[uwsgi]
module = run:app
master = true
processes = 4
socket = 127.0.0.1:5000
chmod-socket = 664
vacuum = true
die-on-term = true

# 启动
uwsgi --ini uwsgi.ini
```

### Nginx 配置

```nginx
# /etc/nginx/sites-available/weibo_app
server {
    listen 80;
    server_name your_domain.com;

    location / {
        proxy_pass http://127.0.0.1:5000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }

    location /static {
        alias /path/to/your/project/static;
        expires 1y;
        add_header Cache-Control "public, immutable";
    }
}
```

### SSL 配置（HTTPS）

```nginx
server {
    listen 443 ssl http2;
    server_name your_domain.com;

    ssl_certificate /path/to/ssl/cert.pem;
    ssl_certificate_key /path/to/ssl/private.key;

    # ... 其他配置
}
```

### Systemd 服务

创建 `/etc/systemd/system/weibo-app.service`：

```ini
[Unit]
Description=Weibo Opinion Analysis App
After=network.target

[Service]
User=www-data
Group=www-data
WorkingDirectory=/path/to/your/project
Environment="PATH=/path/to/your/venv/bin"
ExecStart=/path/to/your/venv/bin/gunicorn -w 4 -b 127.0.0.1:5000 "run:app"
Restart=always

[Install]
WantedBy=multi-user.target
```

```bash
# 启动服务
sudo systemctl start weibo-app
sudo systemctl enable weibo-app

# 查看状态
sudo systemctl status weibo-app

# 查看日志
sudo journalctl -u weibo-app -f
```

## 🔴 Redis 依赖与降级行为

> 逐项按代码核实（2026-10-05，#46）。部署方据此预判「Redis 挂了会发生什么」。
> 结论速览：**Redis 不可用时应用仍可启动并响应**（情感缓存回落内存、任务提交返回
> 503 envelope），但登录撤销、异步任务两类能力出现明显缺口；另有三类状态
> （登录锁定、限流、通知队列）**从来不是共享存储**，多 worker 部署下无论 Redis
> 是否可用都存在进程间不一致。

### 依赖点清单

| # | 依赖点 | Redis 可用时 | Redis 不可用时 | 生产影响 |
|---|--------|--------------|----------------|----------|
| 1 | **JWT jti 黑名单**（logout 作废、会话轮换撤销） | 撤销写入 Redis（SETEX，TTL 对齐 token 剩余寿命），多 worker 共享 | 懒初始化 ping 失败 → **进程内 LRU 兜底**；黑名单查询失败宁可放行（fail-open，不放大故障） | 兜底模式下撤销仅当前 worker 生效：worker A 上 logout，worker B 仍接受该 token（**半失效窗口**）；重启后撤销记录清零，已撤销 token 复活 |
| 2 | **登录失败锁定**（username+IP 5 次锁 15 分钟） | —（**从来不用 Redis**，仅进程内 LRU） | 无降级概念，恒为进程内存 | 多 worker 计数分散：攻击者把请求打到不同 worker 可稀释/绕过阈值；重启丢失全部锁定状态 |
| 3 | **限流**（`@rate_limit` 装饰器，滑动窗口） | —（**从来不用 Redis**，进程内 dict + 线程锁） | 无降级概念，恒为进程内存 | 多 worker 各自独立限流 → 实际总放行量 ≈ 配置值 × worker 数；重启窗口清零 |
| 4 | **情感分析缓存** | redis_client 读写（带重试参数调优） | 连接失败 → **回落内存缓存**（启动日志实测：`Redis连接失败，将使用内存缓存`），仅 WARNING 不阻断启动 | 缓存不跨 worker 共享 → 重复计算（性能损失，正确性不受影响）；重启缓存失效 |
| 5 | **Celery broker / result backend**（爬虫/重训练异步任务、任务状态查询） | 任务经 Redis 队列分发，结果存 Redis | 任务提交抛 kombu/redis 异常 →（#47 修复）转为 503 envelope「任务队列服务暂不可用」；任务状态查询访问 result backend 失败 →（#44 修复）`TaskStatusUnavailable` → 503 envelope。**异步能力整体不可用**（同步接口不受影响） | broker/result 为共享存储，多 worker 天然一致；Redis 重启会丢队列中未执行任务，运行中任务结果丢失（表现为任务状态查询 503/未知） |
| 6 | **WebSocket 与通知队列** | —（**不用 Redis**：SocketIO `async_mode="threading"` 且未配置 message queue；通知队列为进程内 deque） | 无降级概念，恒为进程内存 | 多 worker 下 worker A 广播的实时消息对连在 worker B 上的客户端**不可见**（无跨 worker fanout）；通知队列重启丢待发消息，上限 10000 条 |

### 附加发现（同核过程）

- **爬虫任务运行态**（`running/current_task/progress`）存于模块级进程内 dict：
  多 worker 下「已有任务运行中」的 409 判重只在单 worker 有效，进度跨 worker 不一致。
- 健康检查 `/api/health/details` 会报告 Redis 连接状态（含连接池统计），可作为
  部署侧探活手段；`/ready` 不做 Redis I/O。

### 「无 Redis 时哪些保证失效」汇总

1. **撤销保证失效**：logout/会话旋转后，旧 token 在其他 worker（或重启后的进程）仍有效至其自然过期（`JWT_EXPIRATION_HOURS`，默认见 `.env.example`）。缓解：缩短 token 寿命，或接受单 worker 部署。
2. **异步任务保证失效**：爬虫/重训练的提交接口返回 503，任务无法排队；已排队任务不受影响（存储在 Redis 侧）。
3. **从不受 Redis 保护的状态**（部署时需单独认知，勿误以为配了 Redis 就解决）：登录失败锁定、限流、WebSocket 广播、通知队列、爬虫任务运行态——均为进程内存，多 worker 一致性需要未来引入共享存储改造（当前未实现）。

### 最低部署建议

- **生产（gunicorn -w 2，docker-compose）**：保证 Redis 与应用同生命周期（compose 已含 redis 服务，`depends_on` 启动顺序 + Celery `broker_connection_retry_on_startup=True` 兜底）；监控 Redis 存活（健康检查），Redis 宕机期间避免依赖 logout 的安全审计结论。
- **单机开发 / 演示**：无 Redis 可运行——情感缓存回落内存、任务接口返回 503 envelope（不产生 HTML 500），其余功能不受影响。
- 若未来将锁定/限流/广播迁至 Redis（修复 2/3/6 的多 worker 缺口），属**行为变更**，需另行立项评审，请勿直接实现。

## 🔧 故障排除

### 常见问题

#### 1. 数据库连接失败
```bash
# 检查 MySQL 服务状态
sudo systemctl status mysql

# 检查连接
mysql -u your_user -p -h localhost wb

# 测试 Python 连接
python -c "import pymysql; pymysql.connect(host='localhost', user='your_user', password='your_pass', database='wb')"
```

#### 2. 爬虫无法获取数据
- 检查 Cookie 是否过期
- 更新 User-Agent
- 检查网络连接
- 尝试使用代理

#### 3. 应用启动失败
```bash
# 检查端口占用
netstat -tlnp | grep 5000

# 检查 Python 路径
which python
python --version

# 检查依赖
pip check
```

#### 4. 内存不足
```bash
# 检查内存使用
free -h

# 增加交换空间
sudo fallocate -l 2G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
```

### 日志查看

```bash
# 应用日志
tail -f logs/app.log

# MySQL 日志
tail -f /var/log/mysql/error.log

# 系统日志
journalctl -f
```

### 性能优化

1. **数据库优化**
   ```sql
   -- 添加索引
   CREATE INDEX idx_created_at ON article(created_at);
   CREATE INDEX idx_user_id ON comments(user_id);
   ```

2. **应用优化**
   ```python
   # 启用缓存
   from flask_caching import Cache
   cache = Cache(app, config={'CACHE_TYPE': 'simple'})
   ```

3. **系统优化**
   ```bash
   # 增加文件描述符限制
   echo "www-data soft nofile 65536" >> /etc/security/limits.conf
   echo "www-data hard nofile 65536" >> /etc/security/limits.conf
   ```

## 📞 获取帮助

如果遇到问题，请：

1. 查看项目 Issues
2. 检查日志文件
3. 提供详细的错误信息
4. 说明你的环境配置

---

**最后更新**: 2025年9月20日
认证说明：

- 登录后后端会写入 `HttpOnly` 认证 Cookie，前端页面刷新后依靠 Cookie 恢复会话。
- 如前后端跨域部署，需保证 `ALLOWED_ORIGINS`、代理与 Cookie 域名配置一致。
