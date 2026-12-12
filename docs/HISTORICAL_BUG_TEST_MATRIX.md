# 历史缺陷 → 属性测试追踪矩阵

> 基线：`origin/main` @ `8680ca7`（2026-12-12）。审计范围：全部 111 个 `fix` 提交、
> 152 个 Issue（#5–#166，含 PR 编号交叉）、60 个已合并 PR。
> 第一轮（BUG-01～17，已在主干）见 §1；第二轮（BUG-18～38，本次新增）见 §2。
> 纯依赖升级、纯文档/格式化提交不构成缺陷类，按类别排除见 §4。

## 方法

1. 逐提交审读修复 diff 与对应 Issue，只归类**被破坏的系统性质**（∀ 输入/状态序列的不变式），
   不登记单点复现输入。
2. 能∀ 量化的用 Hypothesis / fast-check 属性、状态机、边界生成；状态空间有限封闭的
   （路由×方法、Alembic 图、CI YAML）用确定性结构测试，生成器只增加噪声。
3. 每条新增测试用变异证明：把历史错误实现或等价错误变异注回代码，测试必须变红（§3）。
4. 属性测试在过程中发现的**仍潜伏的同类缺陷**直接修复并留作回归门禁，逐条标注在「潜伏修复」列。

---

## §1 第一轮（既有，BUG-01～17）

| ID | 历史缺陷（commit/Issue） | 性质 | 测试位置 |
| --- | --- | --- | --- |
| BUG-01 | `7806eb8` 进度 >100%/除零 | progress ∈ [0,100] | `test_historical_bug_properties.py::TestBug01TaskProgressInvariants`（生成域过窄，见 BUG-20 扩展） |
| BUG-02 | `44d2cd0` FTS5 更新不替换 | 重索引驱逐旧 token | 同文件 `TestBug02SearchReindexInvariant` |
| BUG-03 | `c1657e6`/#6 报告路径遍历 | 文件名不得逃逸 tmpdir | 同文件 `TestBug03ReportPathConfinement` |
| BUG-04 | `6001259`/#7 敏感信息泄漏、密钥复用 | 脱敏器不回显原文；`validate()` 拒等值密钥 | 同文件 `TestBug04SanitizationAndSecretIsolation` |
| BUG-05 | `ca0b552`/#10 LIKE 通配符注入 | `escape_like` 只匹配字面子串 | 同文件 `TestBug05SqlSafetyProperties` |
| BUG-06 | `5ca4316`/#11 分页 | 参数钳制 + offset 一致性 | 同文件 `TestBug06PaginationProperties` |
| BUG-07 | `2470e4b`/#14 限流无界增长 | 状态机：窗口配额 + LRU 上界 | 同文件 `RateLimiterStateMachine` |
| BUG-08 | `0d5bc75,91992f4,2003543`/#15 JWT 不吊销 | 已吊销 token 永不验过 | 同文件 `JWTRevocationStateMachine` |
| BUG-09 | `f323547`/#169 管理员名放宽授权 | 授权只绑精确名 | 同文件 `TestBug09AdminAuthzBoundary`（授权侧；注册侧见 BUG-27） |
| BUG-10 | `1539804`/#168 WS 虚假投递成功 | 无订阅者不得报成功 | 同文件 `TestBug10WebSocketDeliverySemantics`（仅空态，见 BUG-26 扩展） |
| BUG-11 | `9a75875`/#104 Rust 桥不等价、迭代器丢数 | 原生/回退路径逐项等价 | 同文件 `TestBug11RustBridgeParity` |
| BUG-12 | `2a54115,0dc31b8`/#5,#8 `/getAllData` 先重定向后鉴权 | 未登录恒 401 | 同文件 `TestBug12ApiAuthAndCsrfProperties` |
| BUG-13 | `95b4580…c84194d`/#27 TEXT 索引缺前缀 | MySQL 下 `sa.text('col(100)')` | 同文件 `TestBug13AlembicTextPrefixIndex`（标识符安全见 BUG-32） |
| BUG-14 | `d968188`/#52 visualMap 空数据崩溃 | 返回有限数 ≥1 | `frontend/tests/historical-bug-properties.test.js` BUG-14（浮点域排除 NaN/Inf，见 BUG-35） |
| BUG-15 | `47c3ccf`/#18、`bea77b8`/#19 拦截器/loading | 2xx+409 接受；loading 开关对称 | 同文件 BUG-15 |
| BUG-16 | `795bb80`/#20 登出不清 tabs | tabs 状态机不变式 | 同文件 BUG-16（干净初态；腐败快照见 BUG-37） |
| BUG-17 | 格式化工具 | 基本域不抛、不出 NaN | 同文件 BUG-17（域外见 BUG-36） |

## §2 第二轮（本次新增，BUG-18～38）

后端文件：`tests/test_historical_bug_properties_round2.py`（`pytestmark = unit`，
由 CI 后端快门 `pytest -m "unit or api"` 自动收录；Hypothesis 已在
`requirements-ci.txt`/`requirements-dev.txt`）。
前端文件：`frontend/tests/historical-bug-properties.test.js`（vitest `tests/**/*.test.js`
自动收录；fast-check 已在 `frontend/package.json`）。

| ID | 历史缺陷（commit/Issue） | 被破坏的性质（∀ 表述） | 测试 | 潜伏修复（本轮） |
| --- | --- | --- | --- | --- |
| BUG-18 | `56c75b3` 新增 `derive_time_range`、#11 provenance | ∀ 任意 items/keys：不抛错；结果 = 可解析值的 (min,max)，无可解析值时长窗 = 当前时刻且 start≤end（tz-aware）；`_report_time_range` 同理且坏日期跳过、坏数据不崩 | `TestBug18DeriveTimeRange`（2 属性，oracle 独立复刻解析口径） | `report_api._report_time_range` 裸 `fromisoformat` 遇坏 trend 日期整请求 500（文件已生成后失败）→ 跳过坏值 |
| BUG-19 | `56c75b3`「全部分析端点」provenance、G-PROV-1/#11 | ∀ data 形状：`success_response` 必带 `meta` 且 data_count>0 ⇒ time_range 非空有序；dict 载荷扁平契约不变；构造器当且仅当计数非法/窗口缺失·畸形·倒序时抛 `ValueError`；`provenance_response` 恒返回单个 Response | `TestBug19ProvenanceConstructors`（6 属性）+ `TestBug19SuccessResponseMeta` | `data_api.success_response` 未传 time_range 被 `except` 吞掉、所有非空响应丢 meta → 从数据推导窗口 + 扁平合并 meta（对齐 `analysis_pipeline` 既有形态）；`_validate` 拒绝 bool/None 计数、字符串端点、倒序窗口（此前均放行后在 `to_dict` 崩） |
| BUG-20 | `7806eb8` 进度溢出（BUG-01 生成域外） | ∀ current/total/progress（含负数、current>total、缺失、None、bool、float、非数值串）：三处实现 progress ∈ [0,100] 且精确等于钳制公式，永不抛错 | `TestBug20TaskProgressClamp`（3 属性，覆盖 task_status/nlp/spider 三实现） | 本地任务 `int(current/total*100)` 未钳制上限/负数、非数值计数直接抛错；spider 回退路径未钳制 → 安全 coercion + 双向钳制三处统一（含 inf/nan 的 OverflowError） |
| BUG-21 | `efc3376`/#13 import 期解析崩溃、`76629c3`/#23 Redis 密码链 | ∀ 环境字符串：int/float/bool/csv 解析永不抛、非法回退默认、float 结果必有限；∀ Redis URL/口令：注入当且仅当 scheme∈{redis,rediss} 且无既有密码，round-trip 解码一致且 host/port/path/query 不变，IPv6 方括号保留；数值 env 名 ⊆ `_NUMERIC_ENVS` 注册集且 Config 内无裸 `int(os.getenv())` | `TestBug21EnvParsers`（5 属性 + AST 结构 + 子进程真实 import + 非 URL 确定性） | `SPIDER_MAX_RETRIES` 仍裸 `int(os.getenv())` 且未注册 → 改 `_parse_int_env` 并注册；`float('inf')` 被当合法配置 → 有限性守卫（解析+validate 双侧）；`_inject_redis_password` 拼回 netloc 丢 IPv6 方括号、`_parse_redis_url` 对非法 IPv6/端口抛错崩 import → 全部回退式安全解析 |
| BUG-22 | `2003543`/#15 登录锁定 | 状态机：∀ (user 大小写变体 × ip) 失败/清除序列，锁定态与模型一致（达 5 次锁定、清除只重置计数不解锁、按 lower(user)+ip 隔离） | `LoginLockoutStateMachine`（25 例 × 40 步） | —（既有实现满足性质） |
| BUG-23 | `0d5bc75`/#15 aud/iss 缺失 | ∀ 伪造 claims（aud/iss 错/空/缺、过期、错钥）：`verify_token` 必拒；仅全字段合法才接受且身份一致；签名段翻转/截断必拒、原 token 不受污染 | `TestBug23JwtClaimEnforcement`（3 属性） | — |
| BUG-24 | `6001259`/#7 加密失败返回明文 | ∀ 非空明文 round-trip 且密文≠明文、长随机口令不在密文中；∀ 垃圾/截断密文必抛 `ValueError` 不返回输入；无密钥时加密必抛 `RuntimeError` | `TestBug24EncryptionFailClosed`（5 属性/用例） | — |
| BUG-25 | `0dc31b8`/#8 CSRF 仅靠 Origin、缺失放行；`dfd1e37` | ∀ 方法×Origin/Referer 场景×凭证轨（Bearer/Cookie/双/无）：安全方法恒放行；写方法有 Origin/Referer 时当且仅当源精确 ∈ 允许集放行（后缀域名拒绝）；两者皆无时 Cookie-only 拒绝、Bearer/无凭证放行给 JWT 层 | `TestBug25CsrfOriginMatrix`（80 例全矩阵） | Referer 校验 `startswith` 前缀匹配放行 `http://localhost:3000.evil.example/…` → 按 `scheme://netloc` 精确匹配 |
| BUG-26 | `1539804`/#168、`18f2608`/#165 WS 投递语义 | 状态机：∀ 连接/认证/订阅状态，`send_to_user` 当且仅当存在已认证且订阅的 sid 时报成功且只发该房间；ALERT 广播只发已认证非排除 sid 快照、快照空则 False；注册表一致性 | `WebSocketDeliveryStateMachine`（25 例 × 30 步） | —（BUG-10 空态扩展为任意混合态） |
| BUG-27 | `f323547`/#169 保留名、`18f2608`/#164 授权口径统一 | 注册当且仅当 `strip().casefold()` 命中保留集时被拒（大小写/空白变体全覆盖）；登录恒按**存储身份**授权发证，输入变体（MySQL CI 排序规则回退行）永不放宽 `is_admin`、token 身份 = 存储名；`validate_admin_credentials` 当且仅当用户名 3–20 字符集内且无空白边、口令 15–32 字符且 ≤72 UTF-8 字节且无空白边时通过 | `TestBug27AdminNameBoundaries`（3 属性） | — |
| BUG-28 | `ca0b552`/#10 手写 SQL 占位符扫描器 | ∀ 模板×参数数：扫描器输出与独立参考分词器逐字节一致（引号内、转义引号、`%%`、未闭合引号全覆盖），当且仅当裸 `%s` 数 ≠ 参数数抛错 | `TestBug28SqlPlaceholderScanner`（120 例，oracle 独立复刻） | 空 params 早退让裸 `%s` 漏过数量校验直达 SQLAlchemy → 删除早退统一抛错 |
| BUG-29 | `5ca4316`/#11 输入校验辅助、`91992f4`/#15 开放重定向 | `get_int_arg` 恒 ∈ [min,max] 且与解析-钳制 oracle 一致；`get_bounded_str` 非标量/bool→默认、否则 strip+截断；`sanitize_text` 输出无裸 `<>"'`；`is_valid_article_id` 当且仅当正则匹配；`_safe_redirect_url` 当且仅当站内单斜杠绝对路径无反斜杠时原样 | `TestBug29RequestValidationHelpers`（5 属性） | — |
| BUG-30 | `2470e4b`/#14 LRU 摊销清扫改造 | 状态机：∀ set/get/delete 序列，get 结果与 OrderedDict LRU 模型一致（get/set 刷新近用、满载淘汰最久未用）、size ≤ 上限；过期条目永不返回、访问即移除、占槽先于存活条目被淘汰、ttl=0 立即过期 | `LruCacheStateMachine` + `TestBug30LruCacheExpiry`（3 确定性边界） | — |
| BUG-31 | `6001259`/#7 `sanitize_dict` 零覆盖 | ∀ 敏感 key（大小写变体）+ 对应格式secret：password/pwd 精确掩码、email/phone/id_card 按各自脱敏函数掩码、非敏感字段与原 dict 不变 | `TestBug31SanitizeDict` | —（嵌套 dict 浅层不递归：无调用方，列入 §5） |
| BUG-32 | #27 迁移标识符、`30ffda5`/#163 账号迁移、`5cfe5bf`/#105 工具链路径、#12 405 契约、#34 覆盖率门禁、#50 文档路径、#26/#164 env 漂移、#56 NOW() 方言 | 结构性有限集 ∀：`/api/*` 错方法恒 JSON envelope 且 code==status（401 先行合规）；Alembic 单头无悬空；`src/**` 无 `NOW()`；compose 变量 ⊆ `.env.example` 键；CI 后端快门含 `--cov=src` 与四件套 env；yaml import ⇒ PyYAML ∈ CI 依赖；TEXT 列标识符非裸标识符必拒；`account_sql` 非法入参必拒、合法仅三语句且口令出现 2 次；工具链文件优先级；文档路径 `::sym/:Sym/:N-M` 后缀归一提取且 DOC_FILES 皆存在 | `TestBug32StructuralInvariants`（6 确定性）+ `TestBug32IndexIdentifierSafety`/`TestBug32AccountSql`/`TestBug32BenchToolchain`/`TestBug32DocumentedPathsExtraction`（4 属性） | `mysql_index_columns` 把任意列名拼进 `sa.text` → 裸标识符校验；`account_sql` 自身零校验 → 复用 `target_config` 规则纵深拒绝；`.env.example` 缺 `COMPOSE_REQUIRE_SERVICE_TOKENS`、`NLP_BACKEND_TIMEOUT` 注释值 30 与代码/compose 默认 20 漂移 → 补键对齐；新增 405 JSON handler（此前落 Werkzeug 默认 HTML 页） |
| BUG-33 | `bfb0bff`/#20 SW 曾缓存鉴权 API | ∀ URL×方法：`/api/*`、`/socket.io/*` 永不 `respondWith`/不写缓存（任意方法）；其余仅 GET 走 cache-first；离线导航回退缓存 shell；成功 GET 才入缓存 | 前端 `BUG-33`（fast-check 80 例 + 2 确定性，vm 级 SW harness，此前零覆盖） | — |
| BUG-34 | `34927c6`/#150 混合 401 跳转去重（既有确定性仅 2 例） | ∀ 批次大小×business/HTTP 401 混合×到达顺序：导航挂起期至多一次登录跳转且目标编码正确，清算后可再次触发 | 前端 `BUG-34`（async 属性 20 例） | — |
| BUG-35 | `d968188`/#52 `resolveVisualMapMax`（BUG-14 域外） | ∀ 数组（含 NaN/±Inf/null/undefined/字符串值/null 条目）：有限且 ≥1，有限值时精确等于其最大值，否则 1000 | 前端 `BUG-35`（100 例） | 单个 NaN 污染 `Math.max`、Infinity 透传重现 #52 崩溃面 → 只取有限值比较 |
| BUG-36 | `25578f7`/#86、`24ad448`/#74 格式化统一 | `formatNumber` ∀ double（含 NaN/Inf）不输出 NaN/Infinity/undefined，非有限→'-'；`formatDuration` 非有限/负数→'-'，有限值精确 ms/s 口径；三个日期格式化永不输出字面 `Invalid Date`（非法回各自空值口径）；`getLogLevel` 优先级 ERROR/CRITICAL>WARNING>INFO>debug | 前端 `BUG-36`（4 属性） | `formatNumber(NaN)` 输出 "NaN"、`formatLocalDate/Time` 输出 "Invalid Date"、`formatDuration(-1e305)` 溢出 "-Infinity ms" → 有限性/负数/日期合法性守卫 |
| BUG-37 | `795bb80`/#20、BUG-16 只测干净初态 | ∀ 腐败持久化快照（重复名/多 Home/Home 非首位/可关闭 Home/无名条目/垃圾条目）：恢复后名称唯一、Home 首位且不可关、非 Home 首见序保留、activeTab 恒指向现有页签 | 前端 `BUG-37`（80 例种子快照属性） | `loadTabsFromStorage` 宽松直通使腐败快照永久破坏不变式 → 恢复时归一化（去重、Home 置首强制不可关、丢弃无名条目） |
| BUG-38 | `47c3ccf`/#18 拦截器 | ∀ HTTP 200 响应体（null/undefined/空串/标量/数组/缺 code）：仅 2xx/409 resolve，其余 reject 普通 `Error`（永不裸 `TypeError`） | 前端 `BUG-38`（60 例） | `response.data` 为 null 时 `res.code` 抛 TypeError 绕过统一错误路径 → 空包络收敛 |

## §3 变异证明（22/22 被杀）

方法：逐个变异体把历史错误实现或等价错误注回代码（定点字符串替换），
只跑对应新测试，要求失败；跑完逐字节恢复原文件（`git status` 复核无残留）。
脚本为一次性验证工具（路径绑定本机 venv/worktree，未入库），变异体与结果如下：

| 变异体 | 注入的错误 | 被杀测试 |
| --- | --- | --- |
| M01 | `derive_time_range` 返回 (max,min) | BUG-18 oracle |
| M02 | 删除 time_range 必填检查 | BUG-19 `test_positive_count_requires_time_range` |
| M03 | `_parse_int_env` 非法值抛错（原 #13 实现） | BUG-21 int 属性 |
| M04 | Redis 密码不注入（原 #23 断链） | BUG-21 round-trip |
| M05 | 锁定永不触发 | BUG-22 状态机 |
| M06 | `verify_token` 删除 aud/iss 校验（原 #15） | BUG-23 forgery |
| M07 | 解密失败返回密文原文（原 #7） | BUG-24 garbage |
| M08 | Referer 前缀匹配（修复前形状） | BUG-25 矩阵（后缀域名例） |
| M09 | `send_to_user` 无收件人仍报成功（#168 型） | BUG-26 状态机 |
| M10 | 注册删除保留名检查 | BUG-27 注册属性 |
| M11 | 登录按输入变体授权（#164 型） | BUG-27 登录属性 |
| M12 | 扫描器把 `%%` 写成 `%` | BUG-28 oracle |
| M13 | 删除 progress 钳制（原 7806eb8） | BUG-20 |
| M14 | `success_response` 恢复丢 meta 的 `ok()` 直返 | BUG-19 success_response |
| M15 | `_report_time_range` 坏日期抛错（修复前形状） | BUG-18 report 属性 |
| M16 | 扫描器恢复空 params 早退（修复前形状） | BUG-28（0 参数×裸 %s） |
| F01 | `resolveVisualMapMax` 恢复裸 `Math.max`（原 #52） | BUG-35 |
| F02 | 删除 `formatNumber` 有限性守卫 | BUG-36 |
| F03 | tabs 恢复删除去重 | BUG-37 |
| F04 | 删除 401 跳转去重标记 | BUG-34 |
| F05 | SW 删除 `/api/` 拦截豁免 | BUG-33 |
| F06 | 删除 request 空体守卫（`res.code` 裸读） | BUG-38 |

**22/22 KILLED，0 SURVIVED。**

## §4 审计排除类（不构成可追溯缺陷或无测试对象）

- 依赖升级/ Dependabot 锁定（无行为缺陷，仅版本轨迹）；纯格式化、纯文档改字、
  纯删除死代码（如 `useTable.js` 随 `30f4d2a` 删除——其竞态性质的历史测试对象已不存在，
  回归风险见 §5）。
- #42 验证码选型（只调研不实施）、#59/#96/#100/#101 等开放功能 Issue（无已修缺陷）。
- CSS 布局类（#63/#73 移动端堆叠、#81 平板段）：jsdom 无布局引擎，已有属性级断言
  （xs/sm props）覆盖可测面，像素级行为不可测。

## §5 仍未覆盖风险（如实登记）

以下经审计确认存在历史同类面，但本轮未建测试（成本/环境/价值排序）：

**后端**
- 直方图分桶与 `find_with_filter` 调用点 LIKE 逐字匹配（G-SQL-2/3）：需种子库往返；
  `escape_like` 本体已有 BUG-05 属性，缺口在调用点接线。
- 导出/搜索 `limit` 非整型与负数语义（G-PERF-1，`limit=-1` 在 SQLite = 无限）：
  需先裁定契约（建议统一走 `coerce_positive_int`）再建属性。
- `count_by_date_range`/`get_hour_distribution` 三实现分叉（G-PERF-2）、分页分区完备性
  （G-PAG-1）：需种子库属性，最佳下一批。
- 预警规则缓存「任意变更后 `get_rules()` 必新鲜」状态机（G-PERF-3）、情感 memo
  截断键碰撞与返回同一可变对象别名污染（G-PERF-5，需先裁定契约）、FTS 多文档
  交错状态机（G-SEARCH-1）、任务状态回退全矩阵（G-TASK-2，已有成对用例）。
- 写接口非 dict body 形状×全路由「400 且零副作用」差分扫描（G-INPUT-2）、
  管理员写路由非管理员角色全量枚举（G-AUTHZ-3，现为三路由样本）、
  Bearer/Cookie 双轨混合凭据全组合（G-AUTHZ-1）、logout/extend 的 Bearer 轨（G-AUTHZ-4）、
  辅助服务近似 header（G-AUX-1）：均为有限枚举×生成体，价值高但需逐路由副作用隔离设计。
- `sanitize_dict` 嵌套结构不递归（当前浅拷贝语义且无调用方）、`sanitize_email` 等
  对不匹配格式透传原文（按模式脱敏的既定语义）、静默时段边界分钟（G-NOTIF-1，低风险）。
- 正确签名但缺 `jti` 的 token 仍可验过（无法吊销）——签发方恒带 jti，
  无密钥者不可伪造，属威胁模型外，登记备查。
- `send_to_room` 非 USER 房间无订阅者仍报 True（当前既定语义，与 USER 房间严格口径不对称），
  若未来收紧需同步改 BUG-26 模型。

**前端**
- 大屏定时器泄漏序列（前端审计 B2）：现实现有 `clearInterval`，既有单测在
  「旧定时器泄漏」下也会绿，缺状态机序列断言。
- 首页搜索防连点、Report 空数据双入口拦截、analysis store 其余四 key 空保护
  （#19 的 772c162）：仅单点覆盖，宜补确定性集成测试，本轮未做。
- 路由守卫 `/me` TTL 到期边界导航级断言（D1，现仅 TTL 内复用 + authSession 到期单测）、
  chinaMap `json()`/注册失败阶段重置（F1，现仅 fetch 失败/`!ok`）、
  控制台告警全视图门禁（F3，`/scripts/smoke_console_noise.py` 未接 CI）、
  禁裸 `fetch('/api/*')` 源码扫描（F4）。
- `check-bundle-budget.mjs` 解析器属性（H19）：脚本顶层执行模型需子进程生成
  HTML×预算×dist 矩阵，本轮未做（CI 构建门禁本体在跑）。
- echarts 按需注册集 ⊆ 视图使用集无测试（F5，低优，非历史缺陷）。

**环境不可测（需外部运行时，CI 覆盖面）**
- 真实 MySQL DDL/新旧卷升级（#166/#170/#171）：靠 CI MySQL job +
  `verify_compose_mysql_*.py`；本地仅结构性断言（单头、无 NOW()、索引标识符）。
- Docker 卷账号迁移真实状态（#163）、GitHub Actions runner/secrets 行为、
  Windows `.bat` 执行（#24）、重型脚本真实执行（#110，仅编译面可测且 CI ruff 已覆盖）。
- 既有缺陷：`tests/test_real_data_apis.py::test_platform_data_does_not_silent_demo_fallback`
  在 `origin/main` 上即断裂（`platform_api` 已无 `querys` 属性，external 标记使其
  不进快门），与本次改动无关，登记待修。

## §6 本地验证证据（本轮）

- 后端：`pytest -m "unit or api"` 全量 **1661 passed**（含新增 55）、
  `ruff check src tests scripts` 全绿；受影响既有文件另行全绿复跑。
- 前端：`vitest run` 全量 **327 passed**（含新增 11）、`npm run build` + `check:bundle`
  在预算内、`tsc --noEmit` 干净、prettier 干净；`npm run lint` 在未触碰的
  配置脚本文件上有既存告警（与 main 逐字节同源，非本轮引入，触碰文件单独 lint 干净）。
- CI 接线：后端新文件 `pytestmark = unit` 自动进入 backend-fast 门禁
  （hypothesis 已在 CI 依赖）；前端新用例自动进入 frontend-fast 的 `test:run`。
  推送后应按 commit SHA 在 GitHub Actions 复核（本地绿 ≠ CI 绿）。
