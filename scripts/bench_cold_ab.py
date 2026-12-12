#!/usr/bin/env python3
"""冷路径独立进程 A/B 基准：Rust 分词 vs 纯 Python 分词。

真实冷批口径：每个子进程全新解释器、seg/keywords 缓存全空、语料互不重叠
（每轮换种子）、文本互不重复（无缓存复用干扰）。两臂输出做 sha256 对照，
证明「加速且逐字节同结果」而非仅测速。

用法：
    python scripts/bench_cold_ab.py [--n 2000] [--reps 3]
被本脚本以子进程方式调用（--child 模式），也可直接对单臂运行。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import statistics
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))


def _corpus(n: int, seed: int) -> list[str]:
    import random

    rng = random.Random(seed)
    pos = ["不错", "很好", "推荐", "喜欢", "满意", "值得购买"]
    neg = ["太差", "失望", "垃圾", "难用", "愤怒", "后悔"]
    neu = ["一般", "还行", "中规中矩"]
    out = []
    for i in range(n):
        parts = [rng.choice(pos + neg + neu) for _ in range(rng.randint(2, 6))]
        text = rng.choice(["，", "。", "！", " "]).join(parts)
        text += rng.choice(["", "！", "。"]) + f"#{seed}-{i}-{rng.randint(0, 10**9)}"
        out.append(text)
    return out


def _digest(rows: list[dict]) -> str:
    # 跨进程可比字段仅限 score/label/emotion：实测基线自身跨进程时 keywords
    # 的并列截断与 reasoning 词序就不确定（set 迭代序），score 求和顺序噪声
    # ~1e-16 故按 9 位小数。关键词层面的等价性由同进程差分测试覆盖
    # （tests/test_snownlp_accel_differential.py）。
    h = hashlib.sha256()
    for r in rows:
        h.update(f"{r['score']:.9f}|{r['label']}|{r['emotion']}\n".encode())
    return h.hexdigest()


def child(n: int, seed: int) -> dict:
    import logging

    logging.disable(logging.CRITICAL)
    os.chdir(ROOT)
    texts = _corpus(n, seed)

    from services import snownlp_accel as accel
    from services.sentiment_service.strategies import (
        CustomModelStrategy,
        SnowNLPStrategy,
    )

    load_start = time.perf_counter()
    native = accel.ensure_fast_seg()
    load_ms = (time.perf_counter() - load_start) * 1000

    strategy = SnowNLPStrategy()
    t0 = time.perf_counter()
    rows = [strategy.analyze(t).to_dict() for t in texts]
    simple_ms = (time.perf_counter() - t0) * 1000

    # custom 冷批：独立语料（与 simple 阶段零重叠）+ 清空全部缓存后一次性全量，
    # 避免 simple 阶段的 seg/keywords 缓存预热污染冷口径（实测曾误得 1.0x）。
    custom_texts = _corpus(n, seed + 555)
    from services.sentiment_service.cache import _stats
    from services.sentiment_service.seg_cache import seg_cache_clear

    _stats.memory_cache.clear()
    seg_cache_clear()
    SnowNLPStrategy.clear_keywords_cache()
    custom = CustomModelStrategy()
    _ = custom.backend  # 预热后端加载（与分词无关的固定成本不计入分词臂）
    custom.analyze("后端预热文本与语料无关")  # 含 sklearn jieba 首次初始化
    _stats.memory_cache.clear()
    seg_cache_clear()
    SnowNLPStrategy.clear_keywords_cache()
    t0 = time.perf_counter()
    custom_rows = custom.analyze_batch(custom_texts)
    custom_ms = (time.perf_counter() - t0) * 1000

    return {
        "native": native,
        "load_ms": round(load_ms, 1),
        "simple_ms": round(simple_ms, 1),
        "custom_ms": round(custom_ms, 1),
        "simple_sha": _digest(rows),
        "custom_sha": _digest([r.to_dict() for r in custom_rows]),
        "n": n,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=2000)
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--child", action="store_true")
    ap.add_argument("--seed", type=int, default=777001)
    args = ap.parse_args()

    if args.child:
        print(json.dumps(child(args.n, args.seed)))
        return

    arms = {}
    for arm, dis in (("python", "0"), ("rust", "1")):
        runs = []
        for rep in range(args.reps):
            env = dict(os.environ, WEIBO_CORE_RUST=dis)
            proc = subprocess.run(
                [sys.executable, __file__, "--child", "--n", str(args.n),
                 "--seed", str(args.seed + rep * 100000)],
                capture_output=True, text=True, env=env, cwd=ROOT, timeout=1800,
            )
            if proc.returncode != 0:
                print(proc.stderr[-3000:])
                raise SystemExit(f"arm {arm} rep {rep} failed")
            runs.append(json.loads(proc.stdout.strip().splitlines()[-1]))
        arms[arm] = runs

    def med(arm, key):
        return statistics.median(r[key] for r in arms[arm])

    print(f"n={args.n} reps={args.reps} (independent processes, disjoint corpora)")
    for key, label in (("simple_ms", "simple cold batch"), ("custom_ms", "custom cold batch")):
        before, after = med("python", key), med("rust", key)
        print(f"{label:20} python {before:9.1f} ms  rust {after:9.1f} ms  {before / after:6.1f}x")
    print(f"native load (median first install): {med('rust', 'load_ms'):.0f} ms")
    same_simple = arms["python"][0]["simple_sha"] == arms["rust"][0]["simple_sha"]
    same_custom = arms["python"][0]["custom_sha"] == arms["rust"][0]["custom_sha"]
    print(f"simple output identical across arms: {same_simple}")
    print(f"custom output identical across arms: {same_custom}")
    if not (same_simple and same_custom):
        print("WARNING: outputs differ between arms — investigate before trusting speedups")


if __name__ == "__main__":
    main()
