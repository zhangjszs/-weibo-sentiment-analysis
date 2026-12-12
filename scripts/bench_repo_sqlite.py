#!/usr/bin/env python3
"""Repository 层查询形状基准（SQLite，可复现；MySQL 口径见文末说明）。

本机无 MySQL/Redis 实例（CI integration job 有真实服务）。本脚本的用途是
在本地/无服务环境下固定 Repository 方法的「耗时 + SQL 语句数 + 返回行数」
基线，回归时可发现 N+1（语句数随行数线性增长）或全表扫描退化。绝对耗时
不可与 MySQL 对照，仅作同机前后对比。

用法: python scripts/bench_repo_sqlite.py [--comments 20000] [--articles 2000]
"""

from __future__ import annotations

import argparse
import os
import statistics
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_TMP = tempfile.mkdtemp(prefix="bench_repo_")
os.environ.setdefault("TEST_DATABASE_URL", f"sqlite:///{_TMP}/bench.db")
os.environ.setdefault("REDIS_URL", "disabled")
sys.path.insert(0, os.path.join(ROOT, "src"))

import logging  # noqa: E402

logging.disable(logging.CRITICAL)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--comments", type=int, default=20000)
    ap.add_argument("--articles", type=int, default=2000)
    args = ap.parse_args()

    from sqlalchemy import event

    import database
    import models  # noqa: F401  (register all tables)
    from models.article import Article
    from models.comment import Comment
    from repositories.article_repository import ArticleRepository
    from repositories.comment_repository import CommentRepository

    engine = database.get_engine()
    database.Base.metadata.create_all(engine)
    session = database.db_session

    regions = ["北京", "上海", "广东", "江苏", "浙江", "四川", "湖北", "湖南"]
    genders = ["m", "f"]
    session.bulk_save_objects(
        [
            Comment(
                comment_id=f"c{i}",
                articleId=i % args.articles,
                created_at=f"2026-12-{1 + i % 28:02d} {i % 24:02d}:00:00",
                content=f"这是第{i}号评论，质量{'不错' if i % 3 else '很差'}，值得{'购买' if i % 5 else '怀疑'}",
                likeNum=(i * 37) % 10000,
                user=f"用户{i % 500}",
                region=regions[i % len(regions)],
                authorGender=genders[i % 2],
                authorAddress=regions[(i + 3) % len(regions)],
                authorAvatar="",
            )
            for i in range(args.comments)
        ]
    )
    import datetime as _dt

    session.bulk_save_objects(
        [
            Article(
                id=f"a{i}",
                content=f"文章{i}：讨论产品质量与服务体验{'很好' if i % 2 else '一般'}",
                created_at=_dt.datetime(2026, 12, 1 + i % 28),
                likeNum=(i * 91) % 50000,
                region=regions[i % len(regions)],
            )
            for i in range(args.articles)
        ]
    )
    session.commit()

    counter = {"n": 0}

    @event.listens_for(engine, "before_cursor_execute")
    def _count(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
        counter["n"] += 1

    crepo = CommentRepository()
    arepo = ArticleRepository()
    probes = [
        ("comment.get_top_liked_comments", lambda: crepo.get_top_liked_comments(20)),
        ("comment.search_by_content", lambda: crepo.search_by_content("不错", limit=1000)),
        ("comment.get_recent_texts", lambda: crepo.get_recent_texts(500)),
        ("comment.count_by_date_range", lambda: crepo.count_by_date_range()),
        ("comment.get_region_distribution", lambda: crepo.get_region_distribution()),
        ("comment.get_all_for_export", lambda: crepo.get_all_for_export(1000)),
        ("article.find_with_filter", lambda: arepo.find_with_filter(limit=100, offset=0)),
    ]
    print(f"seeded comments={args.comments} articles={args.articles} (sqlite file db)")
    print(f"{'probe':36} {'median ms':>10} {'stmts':>6} {'rows':>6}")
    for name, fn in probes:
        fn()  # warm
        times, stmts = [], []
        for _ in range(5):
            counter["n"] = 0
            session.expire_all()
            t0 = time.perf_counter()
            result = fn()
            times.append((time.perf_counter() - t0) * 1000)
            stmts.append(counter["n"])
        n_rows = len(result[0]) if isinstance(result, tuple) else len(result)
        print(
            f"{name:36} {statistics.median(times):10.2f} "
            f"{statistics.median(stmts):6.0f} {n_rows:6d}"
        )
    print(
        "note: SQLite in-process timings are a query-shape regression baseline\n"
        "only. Production figures require CI integration job (real MySQL/Redis)\n"
        "or a staging MySQL instance; do not extrapolate absolute ms."
    )


if __name__ == "__main__":
    main()
