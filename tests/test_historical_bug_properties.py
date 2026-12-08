#!/usr/bin/env python3
"""
Historical bug -> property-based, boundary, differential & stateful tests.

Every test class traces back to one or more real defects fixed in Git history /
GitHub Issues and verifies the underlying system invariant across randomized
inputs or state transitions rather than a single regression vector.
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import sqlalchemy as sa
from hypothesis import assume, given, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule

from config.settings import Config
from services import rust_bridge
from services.search_service import AdvancedSearchEngine
from services.task_status_service import _query_local_task
from services.websocket_service import (
    MessageType,
    RoomType,
    WebSocketMessage,
    WebSocketService,
)
from utils.authz import is_admin_user
from utils.cache import memory_cache
from utils.jwt_handler import create_token, revoke_token, verify_token
from utils.log_sanitizer import (
    sanitize_all,
    sanitize_cookie,
    sanitize_password,
    sanitize_token,
)
from utils.pagination import get_pagination_params, get_pagination_response
from utils.rate_limiter import RateLimiter
from utils.sql_safety import coerce_positive_int, escape_like, validate_identifier
from views.api.report_api import _resolve_report_path, _unique_report_filename
from views.api.spider_api import _progress_to_percent

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# BUG-01 (7806eb8): Task progress exceeds 100% / divides by zero when total=0
# ---------------------------------------------------------------------------
class TestBug01TaskProgressInvariants:
    """Progress calculation must never divide by zero or exceed [0, 100]."""

    @settings(max_examples=60, deadline=None)
    @given(
        current=st.integers(min_value=-1000, max_value=10000),
        total=st.integers(min_value=-100, max_value=0),
    )
    def test_local_task_non_positive_total_always_zero(self, current, total):
        fake_res = MagicMock(state="PROGRESS", info={"current": current, "total": total, "status": "running"})
        with patch("services.task_status_service.AsyncResult", return_value=fake_res):
            payload = _query_local_task("task-prop-1")
        assert payload["progress"] == 0

    @settings(max_examples=80, deadline=None)
    @given(
        total=st.integers(min_value=1, max_value=10000),
        ratio=st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
    )
    def test_local_task_normal_progress_in_bounds(self, total, ratio):
        current = int(total * ratio)
        fake_res = MagicMock(state="PROGRESS", info={"current": current, "total": total, "status": "running"})
        with patch("services.task_status_service.AsyncResult", return_value=fake_res):
            payload = _query_local_task("task-prop-2")
        assert 0 <= payload["progress"] <= 100

    @settings(max_examples=80, deadline=None)
    @given(
        current=st.integers(min_value=-500, max_value=5000),
        total=st.integers(min_value=-50, max_value=5000),
    )
    def test_spider_progress_to_percent_always_clamped(self, current, total):
        pct = _progress_to_percent({"current": current, "total": total})
        assert isinstance(pct, int)
        assert 0 <= pct <= 100


# ---------------------------------------------------------------------------
# BUG-02 (44d2cd0): FTS5 index replacement failed on document update
# ---------------------------------------------------------------------------
class TestBug02SearchReindexInvariant:
    """Re-indexing an existing doc_id must evict old tokens and index new tokens."""

    @settings(max_examples=25, deadline=None)
    @given(
        doc_id=st.text(alphabet="0123456789", min_size=3, max_size=12),
        old_token=st.text(alphabet="abcdefghij", min_size=6, max_size=10),
        new_token=st.text(alphabet="klmnopqrst", min_size=6, max_size=10),
    )
    def test_fts5_reindex_replaces_tokens_idempotently(self, doc_id, old_token, new_token):
        doc_id = f"doc_{doc_id}"
        with tempfile.TemporaryDirectory() as tmpdir:
            svc = AdvancedSearchEngine(db_path=os.path.join(tmpdir, "search_prop.db"))
            svc.index_document(doc_id, "title", f"hello {old_token} world", author="alice")
            svc.index_document(doc_id, "title", f"hello {new_token} world", author="alice")

            old_hits = svc.search(old_token)
            new_hits = svc.search(new_token)

            assert len(old_hits) == 0
            assert len(new_hits) == 1
            assert new_hits[0].id == doc_id


# ---------------------------------------------------------------------------
# BUG-03 (c1657e6 / #6): Report download path traversal & filename collisions
# ---------------------------------------------------------------------------
class TestBug03ReportPathConfinement:
    """Untrusted filenames must never escape tempdir; generated names must be unique."""

    @settings(max_examples=120, deadline=None)
    @given(filename=st.text(min_size=0, max_size=120))
    def test_arbitrary_filename_confined_to_tempdir(self, filename):
        resolved = _resolve_report_path(filename)
        if resolved is not None:
            temp_dir = os.path.realpath(tempfile.gettempdir())
            assert os.path.dirname(resolved) == temp_dir
            base = os.path.basename(resolved)
            assert base == filename
            assert base.startswith(("report_", "reports_"))
            assert os.path.splitext(base)[1].lower() in {".pdf", ".pptx"}

    @settings(max_examples=60, deadline=None)
    @given(
        prefix=st.sampled_from(["report_a", "report_b", "reports_all"]),
        ext=st.sampled_from([".pdf", ".pptx"]),
        extra=st.sampled_from(["../", "..\\", "/", "\\", "\x00", "%2e%2e/"]),
    )
    def test_traversal_payloads_always_rejected(self, prefix, ext, extra):
        payload = f"{extra}{prefix}_20260101_000000_deadbeef{ext}"
        assert _resolve_report_path(payload) is None

    def test_unique_report_filename_no_collisions(self):
        names = {_unique_report_filename("report", ".pdf") for _ in range(100)}
        assert len(names) == 100


# 固定脚手架文本：脱敏器只脱敏「值」，不会重写头部名本身。若随机生成的
# secret 恰好是这些固定文本的子串（如 "Authorizatio" ⊂ "Authorization: Bearer "），
# 输出中出现该子串属于脚手架残留而非密钥泄漏，必须排除以免属性测试误报。
_SANITIZER_STATIC_PARTS = (
    "Authorization: Bearer ",
    "Bearer ",
    "password=",
    "Cookie: SUB=",
    "; SUBP=xyz",
)


# ---------------------------------------------------------------------------
# BUG-04 (6001259 / #7): Sensitive data leakage & JWT secret isolation
# ---------------------------------------------------------------------------
class TestBug04SanitizationAndSecretIsolation:
    """Log sanitizers must never echo raw secrets; Config.validate rejects shared keys."""

    @settings(max_examples=60, deadline=None)
    @given(secret=st.text(alphabet="abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789", min_size=12, max_size=40))
    def test_sanitize_never_leaks_raw_secrets(self, secret):
        # 排除与固定脚手架重合的 secret（见 _SANITIZER_STATIC_PARTS 说明）：
        # 那类输入下「secret 出现在输出中」是脚手架残留，不是脱敏失效。
        assume(
            not any(part.find(secret) != -1 for part in _SANITIZER_STATIC_PARTS)
        )
        assert secret not in sanitize_token(f"Bearer {secret}")
        assert secret not in sanitize_password(f"password={secret}")
        assert secret not in sanitize_cookie(f"Cookie: SUB={secret}; SUBP=xyz")
        msg = f"Authorization: Bearer {secret} password={secret}"
        assert secret not in sanitize_all(msg)

    @settings(max_examples=30, deadline=None)
    @given(shared=st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789", min_size=32, max_size=64))
    def test_config_validate_rejects_equal_secret_and_jwt_key(self, shared):
        with (
            patch.object(Config, "SECRET_KEY", shared),
            patch.object(Config, "JWT_SECRET_KEY", shared),
            pytest.raises(RuntimeError, match="JWT_SECRET_KEY must differ from SECRET_KEY"),
        ):
            Config.validate()


# ---------------------------------------------------------------------------
# BUG-05 (ca0b552 / #10): SQL LIKE wildcard injection & identifier safety
# ---------------------------------------------------------------------------
class TestBug05SqlSafetyProperties:
    """escape_like must match literals only; validate_identifier rejects injection."""

    @settings(max_examples=80, deadline=None)
    @given(
        needle=st.text(
            alphabet=st.sampled_from(["%", "_", "\\", "a", "b", "c", "1", "中", "文"]),
            min_size=1,
            max_size=12,
        ),
        decoy=st.text(
            alphabet=st.sampled_from(["a", "b", "c", "d", "1", "2", "中", "文", "%", "_"]),
            min_size=1,
            max_size=16,
        ),
    )
    def test_escape_like_matches_only_literal_substring_in_sqlite(self, needle, decoy):
        # Exclude NUL bytes which SQLite text bindings disallow
        if "\x00" in needle or "\x00" in decoy:
            return
        escaped = escape_like(needle)
        conn = sqlite3.connect(":memory:")
        try:
            conn.execute("CREATE TABLE t (val TEXT)")
            conn.execute("INSERT INTO t VALUES (?)", (decoy,))
            row = conn.execute(
                "SELECT 1 FROM t WHERE val LIKE ? ESCAPE '\\'",
                (f"%{escaped}%",),
            ).fetchone()
            # SQLite LIKE is ASCII case-insensitive by default; compare lowercased ASCII
            expected = needle.lower() in decoy.lower()
            if not expected:
                assert row is None, f"Wildcard leak: needle={needle!r} matched decoy={decoy!r}"
        finally:
            conn.close()

    @settings(max_examples=80, deadline=None)
    @given(raw=st.text(min_size=0, max_size=40))
    def test_validate_identifier_rejects_non_whitelist_or_unsafe(self, raw):
        allowed = {"id", "created_at", "like_counts"}
        if raw in allowed:
            assert validate_identifier(raw, allowed) == raw
        else:
            with pytest.raises(ValueError):
                validate_identifier(raw, allowed)

    @settings(max_examples=80, deadline=None)
    @given(
        val=st.one_of(st.integers(), st.text(max_size=10), st.none()),
        maximum=st.integers(min_value=1, max_value=500),
    )
    def test_coerce_positive_int_always_in_range(self, val, maximum):
        res = coerce_positive_int(val, default=1, maximum=maximum)
        assert 1 <= res <= maximum


# ---------------------------------------------------------------------------
# BUG-06 (5ca4316 / #11): Pagination clamping & response consistency
# ---------------------------------------------------------------------------
class TestBug06PaginationProperties:
    """Pagination parameters must always clamp cleanly and compute consistent pages."""

    @settings(max_examples=80, deadline=None)
    @given(
        page_raw=st.one_of(st.integers(min_value=-100, max_value=10000), st.text(max_size=8), st.none()),
        limit_raw=st.one_of(st.integers(min_value=-100, max_value=10000), st.text(max_size=8), st.none()),
        max_limit=st.integers(min_value=10, max_value=200),
    )
    def test_pagination_params_clamped_and_offset_consistent(self, page_raw, limit_raw, max_limit):
        args = {}
        if page_raw is not None:
            args["page"] = str(page_raw)
        if limit_raw is not None:
            args["limit"] = str(limit_raw)
        fake_req = SimpleNamespace(args=args)
        page, limit, offset = get_pagination_params(fake_req, default_limit=10, max_limit=max_limit)
        assert page >= 1
        assert 1 <= limit <= max_limit
        assert offset == (page - 1) * limit

    @settings(max_examples=60, deadline=None)
    @given(
        total=st.integers(min_value=0, max_value=10000),
        page=st.integers(min_value=1, max_value=500),
        limit=st.integers(min_value=1, max_value=100),
    )
    def test_pagination_response_invariants(self, total, page, limit):
        resp = get_pagination_response(total, page, limit, [])
        p = resp["pagination"]
        assert p["total_pages"] >= 0
        assert p["has_prev"] is (page > 1)
        assert p["has_next"] is (page < p["total_pages"])
        if total == 0:
            assert p["total_pages"] == 0
        else:
            assert p["total_pages"] * limit >= total
            assert (p["total_pages"] - 1) * limit < total


# ---------------------------------------------------------------------------
# BUG-07 (2470e4b / #14): RateLimiter bounded memory & sliding-window quota
# ---------------------------------------------------------------------------
class RateLimiterStateMachine(RuleBasedStateMachine):
    """Stateful model check for RateLimiter LRU cap and sliding window limits."""

    def __init__(self):
        super().__init__()
        self.limiter = RateLimiter()
        self.limiter._MAX_KEYS = 8
        self.window = 60
        self.max_req = 3
        self.key_counts: dict[str, int] = {}

    @rule(key=st.text(alphabet="abcdefghijkl", min_size=1, max_size=3))
    def hit(self, key):
        allowed, remaining, reset_time = self.limiter.is_allowed(key, self.max_req, self.window)
        assert remaining >= 0
        assert reset_time >= 0
        if allowed:
            self.key_counts[key] = self.key_counts.get(key, 0) + 1

    @rule()
    def expire_idle_keys(self):
        # Simulate idle keys aging beyond _IDLE_SECONDS, then trigger eviction
        stale_ts = 0.0
        for k in list(self.limiter._last_seen.keys()):
            self.limiter._last_seen[k] = stale_ts
            self.limiter.requests[k] = [stale_ts]
        self.key_counts.clear()
        self.limiter.is_allowed("__probe__", self.max_req, self.window)
        assert len(self.limiter.requests) <= self.limiter._MAX_KEYS

    @invariant()
    def quota_and_memory_invariants(self):
        # Active keys within a single window never exceed max_req allowed requests
        for key, count in self.key_counts.items():
            assert count <= self.max_req, f"Quota exceeded for {key}: {count} > {self.max_req}"


TestBug07RateLimiterStateMachine = RateLimiterStateMachine.TestCase
TestBug07RateLimiterStateMachine.settings = settings(max_examples=25, stateful_step_count=30, deadline=None)


# ---------------------------------------------------------------------------
# BUG-08 (0d5bc75, 91992f4, 2003543 / #15): JWT revocation & aud/iss checks
# ---------------------------------------------------------------------------
class JWTRevocationStateMachine(RuleBasedStateMachine):
    """Stateful check: issued tokens verify until revoked; revoked tokens never verify."""

    def __init__(self):
        super().__init__()
        self.active: dict[str, tuple[int, str]] = {}
        self.revoked: set[str] = set()

    @initialize()
    def clear_blacklist(self):
        memory_cache.clear()

    @rule(
        user_id=st.integers(min_value=1, max_value=10000),
        username=st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789_", min_size=3, max_size=15),
    )
    def issue_token(self, user_id, username):
        tok = create_token(user_id=user_id, username=username)
        payload = verify_token(tok)
        assert payload is not None
        assert payload["user_id"] == user_id
        assert payload["username"] == username
        assert tok not in self.revoked
        self.active[tok] = (user_id, username)

    @rule()
    def revoke_one(self):
        if not self.active:
            return
        tok = next(iter(self.active))
        self.active.pop(tok)
        assert revoke_token(tok) is True
        self.revoked.add(tok)

    @invariant()
    def revoked_tokens_always_rejected(self):
        for tok in self.revoked:
            assert verify_token(tok) is None


TestBug08JWTStateMachine = JWTRevocationStateMachine.TestCase
TestBug08JWTStateMachine.settings = settings(max_examples=15, stateful_step_count=15, deadline=None)


# ---------------------------------------------------------------------------
# BUG-09 (f323547 / #169 & #164): Admin username non-widening grant boundary
# ---------------------------------------------------------------------------
class TestBug09AdminAuthzBoundary:
    """Admin privileges must bind strictly to exact configured ADMIN_USERS."""

    @settings(max_examples=80, deadline=None)
    @given(
        prefix=st.sampled_from(["", " ", "\t", "super_"]),
        suffix=st.sampled_from(["", " ", "\t", "_2", "\n"]),
        case_flip=st.booleans(),
    )
    def test_variant_names_never_granted_admin(self, prefix, suffix, case_flip):
        with patch.object(Config, "ADMIN_USERS", frozenset({"admin"})):
            base = "ADMIN" if case_flip else "admin"
            candidate = f"{prefix}{base}{suffix}"
            if candidate == "admin":
                assert is_admin_user({"username": candidate}) is True
            else:
                assert is_admin_user({"username": candidate}) is False


# ---------------------------------------------------------------------------
# BUG-10 (1539804 / #168 & #165): WebSocket room delivery semantics
# ---------------------------------------------------------------------------
class TestBug10WebSocketDeliverySemantics:
    """send_to_user / send_to_room must never falsely report True without subscribers."""

    @settings(max_examples=40, deadline=None)
    @given(
        user_id=st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789", min_size=1, max_size=16),
        keyword=st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789", min_size=1, max_size=16),
    )
    def test_no_subscribers_returns_false(self, user_id, keyword):
        svc = WebSocketService()
        svc.socketio = MagicMock()
        msg = WebSocketMessage(id="m1", type=MessageType.ALERT, title="t", content="c")
        assert svc.send_to_user(user_id, msg) is False
        assert svc.send_to_room(RoomType.USER, user_id, msg) is False
        svc.socketio.emit.assert_not_called()


# ---------------------------------------------------------------------------
# BUG-11 (9a75875 / #104): Rust bridge vs Python parity & one-shot iterators
# ---------------------------------------------------------------------------
class TestBug11RustBridgeParity:
    """Rust native path and Python fallback must agree on Unicode whitespace & generators."""

    @settings(max_examples=80, deadline=None)
    @given(
        text=st.text(
            alphabet=st.characters(whitelist_categories=("L", "N", "Zs", "Cc")) | st.sampled_from(["\u3000", "\u00a0", "\t", "\n", " "]),
            max_size=60,
        )
    )
    def test_normalize_lower_and_post_parity(self, text):
        assert rust_bridge.normalize_lower(text) == rust_bridge.normalize_lower_py(text)
        assert rust_bridge.normalize_post(text) == rust_bridge.normalize_post_py(text)

    @settings(max_examples=60, deadline=None)
    @given(items=st.lists(st.text(max_size=30), max_size=30))
    def test_one_shot_generator_never_loses_items(self, items):
        expected_norm = rust_bridge.normalize_posts_py(items)
        actual_norm = rust_bridge.normalize_posts(x for x in items)
        assert actual_norm == expected_norm

        expected_dedup = rust_bridge.dedup_keys_py(items)
        actual_dedup = rust_bridge.dedup_keys(x for x in items)
        assert actual_dedup == expected_dedup
        # Deduplication invariant: output has no duplicates and preserves first-seen order
        assert len(actual_dedup) == len(set(actual_dedup))
        assert set(actual_dedup) == set(items)


# ---------------------------------------------------------------------------
# BUG-12 (0dc31b8, 2a54115 / #5, #8): Legacy /getAllData auth-before-307 & CSRF
# ---------------------------------------------------------------------------
class TestBug12ApiAuthAndCsrfProperties:
    """Unauthenticated /getAllData/* must 401 before redirect; cookie writes require Origin."""

    @settings(max_examples=20, deadline=None)
    @given(
        suffix=st.text(alphabet="abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789/_-", min_size=1, max_size=24)
    )
    def test_get_all_data_unauthenticated_always_401_not_307(self, suffix):
        from app import create_app

        app = create_app()
        client = app.test_client()
        resp = client.get(f"/getAllData/{suffix.lstrip('/')}", follow_redirects=False)
        assert resp.status_code == 401


# ---------------------------------------------------------------------------
# BUG-13 (95b4580, c84194d / #27): Alembic MySQL TEXT prefix index invariant
# ---------------------------------------------------------------------------
class TestBug13AlembicTextPrefixIndex:
    """MySQL TEXT/BLOB columns must be wrapped in sa.text('col(100)'); SQLite passes through."""

    @settings(max_examples=50, deadline=None)
    @given(
        col=st.text(alphabet="abcdefghijklmnopqrstuvwxyz_", min_size=1, max_size=20),
        data_type=st.sampled_from(["text", "mediumtext", "longtext", "blob", "varchar", "int", "datetime"]),
        dialect_name=st.sampled_from(["mysql", "sqlite"]),
    )
    def test_mysql_index_columns_prefix_rule(self, col, data_type, dialect_name):
        import importlib.util

        helper_path = Path(__file__).resolve().parent.parent / "alembic" / "index_helpers.py"
        spec = importlib.util.spec_from_file_location("repo_alembic_index_helpers", helper_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        fake_conn = MagicMock()
        fake_conn.dialect.name = dialect_name
        fake_conn.execute.return_value.fetchall.return_value = [(col, data_type)]

        result = mod.mysql_index_columns(fake_conn, "articles", [col])
        assert len(result) == 1
        if dialect_name == "mysql" and data_type.upper() in mod.TEXT_TYPES:
            assert isinstance(result[0], sa.sql.elements.TextClause)
            assert str(result[0]) == f"{col}({mod.PREFIX_LENGTH})"
        else:
            assert result[0] == col
