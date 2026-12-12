# 情感分析热路径性能基准（seg 缓存 + 关键词记忆化 + NDJSON 监控日志）

- 提交：7412ace（分支 `perf/empirical-hotpaths`，基于 origin/main 8680ca7）
- 环境：本机 Python 3.12.14（.venv），无 Redis（内存缓存）、无 MySQL（Repository 层不在基准内）
- 负载：200 条评论类文本（三分类各 1/3），`scripts/bench_sentiment_hotpath.py`
- 统计口径：median of 5 次运行（含 1 次 warmup）；`custom uncached` 为 3 次（每轮清空内存缓存 + 新建策略实例）
- 对照方式：同一 worktree、同一机器、同一负载，仅切换实现（`git stash` 前后）

## 端到端结果（200 文本/批）

| 调用形态 | before (ms) | after (ms) | 加速比 |
|---|---:|---:|---:|
| `SnowNLPStrategy` 批量（mode=simple 的核心） | 571.4 | 9.9 | **57.7x** |
| `SentimentService.analyze_batch(mode="simple")` | 579.0 | 13.4 | **43.2x** |
| `analyze_distribution(mode="simple", sample_size=200)` | 620.0 | 13.7 | **45.3x** |
| `analyze_batch(mode="custom")` 未缓存批次 | 2972.5 | 81.3 | **36.6x** |

真·全新文本（无共享子串、无缓存复用，3 轮取中位）：

| 场景 | before (ms) | after (ms) | 加速比 |
|---|---:|---:|---:|
| simple 全新文本冷批 | 272 | 189 | **1.4x** |

生产语义下的补充：数据 API 实际调用的是 `analyze_batch_cached` /
`analyze_distribution_cached`（300s 进程内 memo），**重复刷新已由 memo 命中**；
本次优化作用于 memo 过期后的第一批重算与 custom 模式（`/api/ml/*` 无 memo）。

## Profile 依据（优化前，cProfile，2400 次 analyze）

| 位置 | 累计占比 | 说明 |
|---|---:|---|
| `snownlp/seg` TnT/HMM `tag`+`log_prob` | 94%（7.77/8.25s） | 每条文本被分词 2–5 次（sentiments 1 次 + keywords 按句 n 次） |
| `keywords(10)` TextRank | warm 路径 86% | 每次全量重算 |
| `ModelMonitor.log_prediction` | 3.9ms/条 | 每条预测全量重读+重写 1000 条 JSON 数组 |

## 三项改动（均为零行为变更）

1. **分词 LRU**（`seg_cache.py`）：`snownlp.seg.seg` 透明包装 `lru_cache(50k)`。
   分词是确定性纯函数——同一文本输出恒等，缓存不改变任何打分。
2. **关键词记忆化**（`SnowNLPStrategy._extract_keywords`）：TextRank 对同一文本
   输出恒等，按文本记忆化；列表以共享引用返回，调用方不修改（已验证）。
3. **监控日志 NDJSON 化**（`ModelMonitor`）：追加写 ~14μs/条（原 3.9ms 全量重写，
   ~280x I/O 提速）；读取端兼容旧 JSON 数组格式；超过保留上限 1.5 倍时惰性压缩。
4. **custom 融合单次化**（`_finalize_single_result`）：emotion/融合/keywords 复用
   同一次 `snow.analyze` 结果（原每文本最多分析两次）。

## 正确性验证

- golden 对比：10 条覆盖语料（含讽刺/否定/程度副词/中性边界），优化前后
  `PYTHONHASHSEED=0` 下输出**逐字段一致**（score/label/reasoning/emotion/keywords）。
- 基线自身跨进程 keywords/负向词顺序本就不确定（set 迭代序 + PYTHONHASHSEED），
  对比均在固定 seed 与完整 import 链下进行；custom 模式的微小分数差异定位为
  测试运行期重训练产生的 `best_sentiment_model.pkl` 时间戳差（与本次改动无关，
  已用两轮 patched 运行互证一致）。
- 新增 10 个回归测试（`tests/test_perf_hotpath.py`）：缓存命中语义、NDJSON 兼容
  读取/压缩、`log_prediction < 1ms` 门禁、单次 analyze 复用。
- 全量回归：`pytest -m "unit or api"` 1616 passed（基线 1606 + 新增 10），ruff 绿。

## 剩余瓶颈与理论上限

- **全新文本冷路径（~0.95ms/条）**：snownlp HMM 分词 ~1.6ms/条为绝对主导。
  换 jieba（实测快 54x）会使 Bayes 输入分布改变——60 条漂移样本出现 2 个标签
  翻转（mean |Δ|=0.064, max 0.862），**改变行为，不采用**；除非重新训练 Bayes。
  因此冷路径理论上限 ≈ 1.4x（已达到）。
- **warm 路径（0.05–0.4ms/条）**：剩余为 TextRank 首算 + 词典/规则封账，
  理论上限受纯 Python TextRank 支配；再快需换 numpy 化 TextRank 或 C 扩展，
  收益 <2x，性价比低，未做。
- **未测层面**：Repository/MySQL、Redis 缓存、词云（1800s 文件缓存兜底）与
  前端 bundle（已受预算门禁约束）——本机无 MySQL/Redis 实例，无法做同负载
  前后对比，留待 CI integration 环境补充。

---

# 追加：Rust 分词加速与冷路径复测（阶段三/四）

- 环境同上；负载：2000 条全新文本、独立子进程、双臂独立语料（`scripts/bench_cold_ab.py`，
  每阶段独立种子 + 清缓存；后端 jieba 首次初始化预热排除，与分词无关）
- 等价性：`tests/test_snownlp_accel_differential.py`——10,018 条多样化文本 seg 逐条一致、
  标签子集一致、simple/custom 全字段同进程一致；异常输入（孤代理/NUL/2000 字）覆盖；
  扩展禁用（`WEIBO_CORE_RUST=0`）子进程回退验证。CI `rust-core` job 现构建 wheel 后真跑该套件。

| 场景（冷批 n=2000，median×3） | 纯 Python | Rust（同代码其余部分） | 加速 |
|---|---:|---:|---:|
| seg 本体（`scripts/bench_snownlp_seg.py`） | 2.10ms/条 | 0.024ms/条 | **~89x** |
| simple analyze 冷批 | 780–905ms | 144–203ms | **4.4–5.4x** |
| custom analyze 冷批 | 1296–1808ms | 548–812ms | **1.9–3.3x** |
| SnowNLP sentiments+keywords | 3.67ms | 0.035ms | **~106x** |

注：custom 两轮间波动大（共享日志文件、机器负载），报区间不报单点。
Rust 模型一次性加载 ~1.1–1.5s（懒加载于首次 analyze）；扩展缺失自动回退 Python。

阶段四同批落地的三项零行为优化：分词单趟 `_split`、跳过无用的 SnowNLP BM25 初始化
（`_make_snownlp`，`__new__` 只设 doc）、ModelMonitor 进程内单例。NDJSON 行数统计摊薄
（每 32 次追加数一次）消除冷批剖析发现的 ~0.75ms/条计数开销。

## 剩余冷成本（Rust 后 profile）与阻塞项

- **TextRank `solve`**：冷 simple 的最大剩余项（纯 Python 迭代至收敛）。Rust 化需逐位
  复刻浮点迭代与并列截断，keywords 边界项本身跨进程即不确定，收益/风险不划算，未做。
- **sklearn 后端 jieba 预处理**：custom 冷批的固定成本（~0.17ms/条），其分词结果即模型
  输入分布，替换即行为变更（同 jieba 换 snownlp 的否决理由），不做。
- **MySQL/Redis**：本机无实例。`scripts/bench_repo_sqlite.py` 给出查询形状基线
  （20k 评论：各探针 1–2 条 SQL、无 N+1；find_with_filter 2 条为 count+page 正常形态），
  绝对值仅限 SQLite 同机对照。真实数字以 CI integration job（成功）与 staging 为准。
- **前端**：bundle 预算门禁内（入口 JS 284KB/327KB）；`china.json`（984KB 源文件）已懒加载
  且走静态缓存，无浏览器级计时证据前不做猜测性优化。
- 10x 全链路冷目标未达成：分词本体 ~89x 已远超，但 TextRank + jieba 后端构成全链路地板
  （simple 冷批理论上限约 6x、custom 约 3x，按当前剖面）。
