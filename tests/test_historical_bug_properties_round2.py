#!/usr/bin/env python3
"""
Historical bug -> property tests, round 2 (audit of all fix commits/issues/PRs).

Round 1 (test_historical_bug_properties.py) covered BUG-01..13 backend and
BUG-14..17 frontend. This file continues the traceability numbering from the
full-history audit (111 ``fix`` commits, 152 issues, merged PRs) and covers
the remaining defect classes. Where a property exposed a still-live defect,
the production fix lands in the same change and the property is the
regression guard; the defect->test->mutation matrix lives in
docs/HISTORICAL_BUG_TEST_MATRIX.md.
"""

from __future__ import annotations

import ast
import importlib.util
import math
import os
import re
import subprocess
import sys
import tempfile
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import urlparse

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule

from config.settings import (
    Config,
    _inject_redis_password,
    _parse_bool_env,
    _parse_csv_env,
    _parse_float_env,
    _parse_int_env,
    _parse_redis_url,
)
from services import nlp_task_service
from services.admin_provisioning import validate_admin_credentials
from services.search_service import (
    AdvancedSearchEngine,  # noqa: F401  (import parity w/ round 1)
)
from services.task_status_service import _query_local_task as _query_local_main
from services.websocket_service import (
    ConnectionInfo,
    MessageType,
    RoomType,
    WebSocketMessage,
    WebSocketService,
)
from utils.cache import LRUCache, memory_cache
from utils.data_provenance import (
    demo_meta,
    derive_time_range,
    experimental_meta,
    provenance_response,
    real_meta,
)
from utils.encryption import decrypt_value, encrypt_value
from utils.jwt_handler import JWT_AUDIENCE, JWT_ISSUER, create_token, verify_token
from utils.log_sanitizer import LogSanitizer
from utils.query import _build_named_params
from utils.request_validation import (
    get_bounded_str,
    get_int_arg,
    is_valid_article_id,
    sanitize_text,
)
from views.api.spider_api import _progress_to_percent

pytestmark = pytest.mark.unit

PROJECT_ROOT = Path(__file__).resolve().parent.parent

_MINI_APP = None


def _mini_app():
    global _MINI_APP
    if _MINI_APP is None:
        from flask import Flask

        _MINI_APP = Flask("prop-round2")
    return _MINI_APP


def _safe_int_oracle(value) -> int:
    """Independent restatement of the progress-count coercion contract."""
    if isinstance(value, bool) or value is None:
        return 0
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        try:
            return int(float(value))
        except (TypeError, ValueError, OverflowError):
            return 0


def _progress_oracle(current, total) -> int:
    cur, tot = _safe_int_oracle(current), _safe_int_oracle(total)
    if tot <= 0:
        return 0
    return max(0, min(100, int(cur / tot * 100)))


# ---------------------------------------------------------------------------
# BUG-18 (56c75b3 / #11): derive_time_range & _report_time_range totality
# ---------------------------------------------------------------------------
_AWARE_DT = st.datetimes(
    min_value=datetime(2000, 1, 1, tzinfo=UTC),
    max_value=datetime(2035, 12, 31, tzinfo=UTC),
    timezones=st.just(UTC),
)
_NAIVE_DT = st.datetimes(min_value=datetime(2000, 1, 1), max_value=datetime(2035, 12, 31))


def _expected_derived(items, keys):
    parsed = []
    for item in items:
        raw = None
        if isinstance(item, dict):
            for key in keys:
                if item.get(key):
                    raw = item[key]
                    break
        elif isinstance(item, (datetime, str)):
            raw = item
        if raw is None:
            continue
        if isinstance(raw, str):
            try:
                raw = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            except ValueError:
                continue
        if not isinstance(raw, datetime):
            continue
        parsed.append(raw if raw.tzinfo is not None else raw.replace(tzinfo=UTC))
    return parsed


_ITEM = st.one_of(
    _AWARE_DT,
    _NAIVE_DT,
    _AWARE_DT.map(lambda d: d.isoformat()),
    _NAIVE_DT.map(lambda d: d.isoformat()),
    _AWARE_DT.map(lambda d: d.isoformat().replace("+00:00", "Z")),
    st.text(max_size=24),
    st.integers(max_value=10_000),
    st.none(),
    st.dictionaries(
        st.sampled_from(["ts", "other"]),
        st.one_of(_AWARE_DT, _NAIVE_DT, st.text(max_size=24), st.none()),
        max_size=3,
    ),
)


class TestBug18DeriveTimeRange:
    """∀ items/keys: never throws; (min,max) of parseable values or now-window."""

    @settings(max_examples=80, deadline=None)
    @given(items=st.lists(_ITEM, max_size=12))
    def test_derive_time_range_oracle(self, items):
        expected = _expected_derived(items, ("ts",))
        before = datetime.now(UTC)
        start, end = derive_time_range(items, "ts")
        after = datetime.now(UTC)
        assert start.tzinfo is not None and end.tzinfo is not None
        assert start <= end
        if expected:
            assert (start, end) == (min(expected), max(expected))
        else:
            assert start == end
            assert before <= start <= after

    @settings(max_examples=80, deadline=None)
    @given(
        items=st.lists(
            st.one_of(
                st.dictionaries(
                    st.sampled_from(["date", "x"]),
                    st.one_of(
                        st.text(max_size=20),
                        _AWARE_DT,
                        _NAIVE_DT,
                        st.integers(max_value=99_999_999),
                        st.none(),
                    ),
                    max_size=2,
                ),
                st.text(max_size=10),
                st.none(),
            ),
            max_size=10,
        )
    )
    def test_report_time_range_never_raises(self, items):
        from views.api.report_api import _report_time_range

        parsed = []
        for item in items:
            if not isinstance(item, dict) or not item.get("date"):
                continue
            try:
                parsed.append(datetime.fromisoformat(str(item.get("date"))[:10]))
            except ValueError:
                continue
        before = datetime.now(UTC)
        start, end = _report_time_range({"trend": items})
        after = datetime.now(UTC)
        assert start.tzinfo is not None and start <= end
        if parsed:
            assert (start, end) == (
                min(parsed).replace(tzinfo=UTC),
                max(parsed).replace(tzinfo=UTC),
            )
        else:
            assert end - start == timedelta(days=7)
            assert before <= end <= after


# ---------------------------------------------------------------------------
# BUG-19 (56c75b3 / #11): provenance constructors + success_response meta
# ---------------------------------------------------------------------------
_CTORS = {
    id(real_meta): (real_meta, "real", False),
    id(demo_meta): (demo_meta, "demo", True),
    id(experimental_meta): (experimental_meta, "experimental", False),
}
_DT_PAIR = st.builds(
    lambda a, b: (a, b) if a <= b else (b, a),
    _AWARE_DT,
    _AWARE_DT,
)
_RANGE_OK = st.one_of(
    st.none(),
    st.just((None, None)),
    _DT_PAIR,
    _DT_PAIR.map(lambda p: (p[0], None)),
    _DT_PAIR.map(lambda p: (None, p[1])),
)


class TestBug19ProvenanceConstructors:
    @settings(max_examples=60, deadline=None)
    @given(count=st.integers(min_value=0, max_value=10_000), time_range=_RANGE_OK)
    def test_valid_combos_build_consistent_meta(self, count, time_range):
        assume(count == 0 or time_range is not None)
        for ctor, source_type, is_demo in _CTORS.values():
            meta = ctor(topic="t", data_count=count, time_range=time_range).to_dict()
            assert meta["source_type"] == source_type
            assert meta["is_demo"] is is_demo
            assert meta["data_count"] == count
            if time_range is None:
                assert meta["time_range"] == {"start": None, "end": None}
            else:
                assert meta["time_range"]["start"] == (
                    time_range[0].isoformat() if time_range[0] else None
                )
                assert meta["time_range"]["end"] == (
                    time_range[1].isoformat() if time_range[1] else None
                )

    @settings(max_examples=60, deadline=None)
    @given(
        bad_count=st.one_of(
            st.integers(min_value=-10_000, max_value=-1),
            st.floats(min_value=-100, max_value=10_000),
            st.text(max_size=8),
            st.booleans(),
            st.none(),
        ),
        time_range=_RANGE_OK,
    )
    def test_invalid_data_count_always_rejected(self, bad_count, time_range):
        for ctor, _, _ in _CTORS.values():
            with pytest.raises(ValueError):
                ctor(topic="t", data_count=bad_count, time_range=time_range)

    @settings(max_examples=40, deadline=None)
    @given(count=st.integers(min_value=1, max_value=10_000))
    def test_positive_count_requires_time_range(self, count):
        for ctor, _, _ in _CTORS.values():
            with pytest.raises(ValueError, match="time_range is required"):
                ctor(topic="t", data_count=count, time_range=None)

    @settings(max_examples=60, deadline=None)
    @given(
        bad_range=st.one_of(
            _DT_PAIR.map(lambda p: (p[1], p[0]) if p[0] < p[1] else None),
            st.builds(lambda s, d: (s, d), st.text(max_size=20), _AWARE_DT),
            st.builds(lambda d, s: (d, s), _AWARE_DT, st.text(max_size=20)),
            st.builds(lambda a, b: (a, b), st.integers(max_value=9999), st.integers(max_value=9999)),
            _AWARE_DT.map(lambda d: (d,)),
            _DT_PAIR.map(lambda p: (p[0], p[1], p[0])),
            st.text(max_size=20),
        )
    )
    def test_malformed_time_range_always_rejected(self, bad_range):
        assume(bad_range is not None)
        for ctor, _, _ in _CTORS.values():
            with pytest.raises(ValueError):
                ctor(topic="t", data_count=1, time_range=bad_range)

    @settings(max_examples=40, deadline=None)
    @given(
        code=st.sampled_from([200, 201, 202, 204, 400, 401, 403, 404, 405, 409, 422, 500]),
        pair=_DT_PAIR,
    )
    def test_provenance_response_single_response(self, code, pair):
        with _mini_app().app_context():
            meta = real_meta(topic="t", data_count=3, time_range=pair)
            resp = provenance_response({"k": "v"}, meta, code=code)
            assert not isinstance(resp, tuple)
            assert resp.status_code == code
            body = resp.get_json()
            assert body["code"] == code
            assert body["data"]["meta"] == meta.to_dict()
            assert body["data"]["data"] == {"k": "v"}

    @settings(max_examples=40, deadline=None)
    @given(limits=st.lists(st.text(max_size=20), max_size=5))
    def test_meta_immutable_and_limitations_copied(self, limits):
        meta = real_meta(topic="t", data_count=0, limitations=list(limits))
        out = meta.to_dict()
        out["limitations"].append("mutated")
        assert meta.to_dict()["limitations"] == limits
        with pytest.raises(AttributeError):
            meta.data_count = 99


class TestBug19SuccessResponseMeta:
    """G-PROV-1: data_api.success_response must never silently drop meta."""

    @settings(max_examples=50, deadline=None)
    @given(
        data=st.one_of(
            st.lists(
                st.one_of(
                    st.dictionaries(
                        st.text(alphabet="abc_", min_size=1, max_size=12),
                        st.one_of(st.text(max_size=20), st.integers(max_value=1000), _AWARE_DT.map(str)),
                        max_size=4,
                    ),
                    st.integers(max_value=1000),
                    st.text(max_size=12),
                ),
                max_size=8,
            ),
            st.dictionaries(
                st.text(alphabet="abc", min_size=1, max_size=8),
                st.one_of(st.text(max_size=16), st.integers(max_value=100)),
                max_size=4,
            ),
            st.text(max_size=16),
            st.integers(max_value=1000),
            st.none(),
        )
    )
    def test_success_response_always_carries_meta(self, data):
        from views.api.data_api import success_response

        with _mini_app().app_context():
            resp = success_response(data)
            assert not isinstance(resp, tuple)
            assert resp.status_code == 200
            body = resp.get_json()
            meta = body["data"]["meta"]
            expected_count = len(data) if isinstance(data, (list, dict)) else 0
            assert meta["data_count"] == expected_count
            assert meta["source_type"] == "real"
            if expected_count > 0:
                start, end = meta["time_range"]["start"], meta["time_range"]["end"]
                assert start is not None and end is not None
                assert start <= end
            else:
                assert meta["time_range"] == {"start": None, "end": None}
            if isinstance(data, dict):
                # dict 载荷：扁平契约保持（res.data.<field>），meta 仅注入同层
                for key, value in data.items():
                    if key != "meta":
                        assert body["data"][key] == value
            elif data is not None:
                assert body["data"]["data"] == data


# ---------------------------------------------------------------------------
# BUG-20 (7806eb8): task progress clamped for every input shape
# ---------------------------------------------------------------------------
_RAW_COUNT = st.one_of(
    st.integers(min_value=-1_000_000, max_value=1_000_000),
    st.floats(min_value=-1e6, max_value=1e6),
    st.sampled_from(["abc", "1.5", "", " 42 ", "inf", "-inf", "nan", "1e3", "+7"]),
    st.booleans(),
    st.none(),
)


class TestBug20TaskProgressClamp:
    @settings(max_examples=60, deadline=None)
    @given(current=_RAW_COUNT, total=_RAW_COUNT, include_total=st.booleans())
    def test_local_main_task_progress_clamped(self, current, total, include_total):
        info = {"current": current, "status": "running"}
        if include_total:
            info["total"] = total
        fake = MagicMock(state="PROGRESS", info=info)
        with patch("services.task_status_service.AsyncResult", return_value=fake):
            payload = _query_local_main("tid-20")
        expected = _progress_oracle(current, total if include_total else 0)
        assert payload["progress"] == expected
        assert 0 <= payload["progress"] <= 100

    @settings(max_examples=60, deadline=None)
    @given(current=_RAW_COUNT, total=_RAW_COUNT)
    def test_local_nlp_task_progress_clamped(self, current, total):
        fake = MagicMock(state="PROGRESS", info={"current": current, "total": total, "status": "x"})
        with patch("services.nlp_task_service.AsyncResult", return_value=fake):
            payload = nlp_task_service._query_local_task("tid-20n")
        assert payload["progress"] == _progress_oracle(current, total)

    @settings(max_examples=60, deadline=None)
    @given(
        meta=st.one_of(
            st.none(),
            st.text(max_size=10),
            st.dictionaries(
                st.sampled_from(["current", "total", "progress", "other"]),
                _RAW_COUNT,
                max_size=4,
            ),
        )
    )
    def test_spider_progress_to_percent_clamped(self, meta):
        pct = _progress_to_percent(meta)
        assert isinstance(pct, int) and not isinstance(pct, bool)
        assert 0 <= pct <= 100
        if isinstance(meta, dict):
            tot = _safe_int_oracle(meta.get("total", 0))
            if tot > 0:
                expected = _progress_oracle(meta.get("current", 0), meta.get("total", 0))
            else:
                expected = max(0, min(100, _safe_int_oracle(meta.get("progress", 0))))
            assert pct == expected


# ---------------------------------------------------------------------------
# BUG-21 (efc3376 #13 / 76629c3 #23): env parsers + redis url round-trip
# ---------------------------------------------------------------------------
class TestBug21EnvParsers:
    @settings(max_examples=80, deadline=None)
    @given(raw=st.text(max_size=30))
    def test_parse_int_env_never_raises(self, raw):
        assume("\x00" not in raw)  # execve 环境字符串不可能含 NUL（OS 层不表达）
        with patch.dict(os.environ, {"PROPTEST_INT": raw}):
            result = _parse_int_env("PROPTEST_INT", 7)
        stripped = raw.strip()
        try:
            expected = int(stripped) if stripped else 7
        except ValueError:
            expected = 7
        assert result == expected and isinstance(result, int)

    @settings(max_examples=80, deadline=None)
    @given(raw=st.text(max_size=30))
    def test_parse_float_env_never_raises_and_finite(self, raw):
        assume("\x00" not in raw)
        with patch.dict(os.environ, {"PROPTEST_FLOAT": raw}):
            result = _parse_float_env("PROPTEST_FLOAT", 2.5)
        stripped = raw.strip()
        try:
            parsed = float(stripped) if stripped else 2.5
            expected = parsed if math.isfinite(parsed) else 2.5
        except ValueError:
            expected = 2.5
        assert result == expected and math.isfinite(result)

    @settings(max_examples=60, deadline=None)
    @given(raw=st.text(max_size=30))
    def test_parse_bool_and_csv_env(self, raw):
        assume("\x00" not in raw)
        with patch.dict(os.environ, {"PROPTEST_BOOL": raw, "PROPTEST_CSV": raw}):
            assert _parse_bool_env("PROPTEST_BOOL", False) == (
                raw.strip().lower() in {"1", "true", "yes", "on"}
            )
            expected_csv = [p.strip() for p in raw.split(",") if p.strip()] if raw else []
            assert _parse_csv_env("PROPTEST_CSV") == expected_csv

    @settings(max_examples=80, deadline=None)
    @given(url=st.text(max_size=60))
    def test_parse_redis_url_never_raises(self, url):
        result = _parse_redis_url(url)
        assert set(result) == {"host", "port", "db", "password"}
        assert isinstance(result["host"], str) and result["host"]
        assert isinstance(result["port"], int) and 0 < result["port"] <= 65535
        assert isinstance(result["db"], int)

    @settings(max_examples=80, deadline=None)
    @given(
        password=st.text(
            alphabet=st.sampled_from("abcXYZ019@:/?#[]!$&'()*+,;=-._~%\" "),
            min_size=1,
            max_size=24,
        ),
        scheme=st.sampled_from(["redis", "rediss", "http", "postgres"]),
        host_kind=st.sampled_from(["name", "ipv4", "ipv6"]),
        userinfo=st.sampled_from(["", "user@", "user:oldpass@", ":oldpass@"]),
        port=st.sampled_from([None, 6379, 6380]),
        suffix=st.sampled_from(["/0", "/2", "", "/0?db=1"]),
    )
    def test_inject_redis_password_roundtrip(self, password, scheme, host_kind, userinfo, port, suffix):
        host = {"name": "redis-host", "ipv4": "127.0.0.1", "ipv6": "[::1]"}[host_kind]
        netloc_host = f"{host}:{port}" if port else host
        url = f"{scheme}://{userinfo}{netloc_host}{suffix}"
        result = _inject_redis_password(url, password)
        parsed_in, parsed_out = urlparse(url), urlparse(result)
        has_existing = parsed_in.password is not None
        if scheme not in ("redis", "rediss") or has_existing:
            assert result == url
        else:
            # urlparse 的 .password 不做 percent-decode；消费端（redis-py）会解码，
            # 故以 unquote 后的值做 round-trip 断言
            from urllib.parse import unquote

            assert unquote(parsed_out.password or "") == password
            assert parsed_out.hostname == parsed_in.hostname
            assert (parsed_out.port or None) == (parsed_in.port or None)
            assert parsed_out.scheme == scheme
            assert parsed_out.path == parsed_in.path
            assert parsed_out.query == parsed_in.query

    def test_inject_non_url_untouched(self):
        for url in ("disabled", "", "memory://broker", "not a url"):
            assert _inject_redis_password(url, "secret-pw") == url

    def test_spider_retries_env_parity_ast(self):
        """Every numeric env consumed via parser must be registered in _NUMERIC_ENVS,
        and no raw int()/float()(os.getenv(...)) may remain in Config (the #13 shape)."""
        tree = ast.parse((PROJECT_ROOT / "src" / "config" / "settings.py").read_text())
        parser_names = {"_parse_int_env", "_parse_float_env"}
        used_numeric: set[str] = set()
        raw_calls: list[str] = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            func_name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
            if func_name in parser_names and node.args and isinstance(node.args[0], ast.Constant):
                used_numeric.add(str(node.args[0].value))
            if func_name in {"int", "float"} and node.args:
                inner = node.args[0]
                if (
                    isinstance(inner, ast.Call)
                    and isinstance(inner.func, ast.Attribute)
                    and inner.func.attr == "getenv"
                ):
                    raw_calls.append(ast.dump(node))
        assert raw_calls == []
        registered = {name for name, _ in Config._NUMERIC_ENVS}
        assert used_numeric <= registered
        assert "SPIDER_MAX_RETRIES" in registered

    def test_spider_max_retries_garbage_no_import_crash(self):
        src = str(PROJECT_ROOT / "src")
        code = (
            f"import sys; sys.path.insert(0, {src!r});"
            "import dotenv; dotenv.load_dotenv = lambda: None;"
            "from config.settings import Config;"
            "print(Config.SPIDER_RETRIES)"
        )
        env = dict(os.environ, SPIDER_MAX_RETRIES="not-a-number", FLASK_ENV="development")
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=60)
        assert proc.returncode == 0, proc.stderr
        assert proc.stdout.strip().splitlines()[-1] == "3"


# ---------------------------------------------------------------------------
# BUG-22 (2003543 / #15): login lockout state machine
# ---------------------------------------------------------------------------
_LOCKOUT_USERS = ["Alice", "alice", "BOB", "bob", "Carol"]
_LOCKOUT_IPS = ["1.1.1.1", "2.2.2.2", ""]


class LoginLockoutStateMachine(RuleBasedStateMachine):
    """Model: per (lower(user), ip) counter; >=MAX_FAILURES latches lock;
    clear resets counter only (never the lock). Case variants share a key."""

    def __init__(self):
        super().__init__()
        self.model: dict[tuple[str, str], dict] = {}

    def _entry(self, user, ip):
        return self.model.setdefault((user.lower(), ip or "-"), {"count": 0, "locked": False})

    @initialize()
    def _reset(self):
        from utils import login_lockout

        for user in _LOCKOUT_USERS:
            for ip in _LOCKOUT_IPS:
                memory_cache.delete(login_lockout._lock_key(user, ip))
                memory_cache.delete(login_lockout._fail_key(user, ip))
        self.model = {}

    @rule(user=st.sampled_from(_LOCKOUT_USERS), ip=st.sampled_from(_LOCKOUT_IPS))
    def record_failure(self, user, ip):
        from utils import login_lockout

        login_lockout.record_failure(user, ip)
        entry = self._entry(user, ip)
        entry["count"] += 1
        if entry["count"] >= login_lockout.MAX_FAILURES:
            entry["locked"] = True
            entry["count"] = 0

    @rule(user=st.sampled_from(_LOCKOUT_USERS), ip=st.sampled_from(_LOCKOUT_IPS))
    def clear_failures(self, user, ip):
        from utils import login_lockout

        login_lockout.clear_failures(user, ip)
        self._entry(user, ip)["count"] = 0

    @invariant()
    def lock_state_matches_model(self):
        from utils import login_lockout

        for user in _LOCKOUT_USERS:
            for ip in _LOCKOUT_IPS:
                expected = self.model.get((user.lower(), ip or "-"), {"locked": False})["locked"]
                assert login_lockout.is_locked(user, ip) is expected


TestBug22LoginLockout = LoginLockoutStateMachine.TestCase
TestBug22LoginLockout.settings = settings(max_examples=25, stateful_step_count=40, deadline=None)


# ---------------------------------------------------------------------------
# BUG-23 (0d5bc75 / #15): JWT claim enforcement under arbitrary forgery
# ---------------------------------------------------------------------------
class TestBug23JwtClaimEnforcement:
    @settings(max_examples=80, deadline=None)
    @given(
        user_id=st.integers(min_value=1, max_value=10**9),
        username=st.text(alphabet="abcXYZ_019", min_size=1, max_size=16),
        aud=st.sampled_from(["correct", "wrong", "empty", "omit"]),
        iss=st.sampled_from(["correct", "wrong", "empty", "omit"]),
        exp_offset_hours=st.integers(min_value=-200, max_value=200),
        key_kind=st.sampled_from(["correct", "wrong", "short"]),
    )
    def test_only_fully_valid_claims_verify(self, user_id, username, aud, iss, exp_offset_hours, key_kind):
        import jwt as pyjwt

        correct_key = Config.JWT_SECRET_KEY
        assume(bool(correct_key))
        key = {"correct": correct_key, "wrong": "wrong-key-" * 4, "short": "x"}[key_kind]
        payload = {
            "user_id": user_id,
            "username": username,
            "jti": uuid.uuid4().hex,
            "iat": datetime.now(UTC),
            "exp": datetime.now(UTC) + timedelta(hours=exp_offset_hours),
        }
        if aud == "correct":
            payload["aud"] = JWT_AUDIENCE
        elif aud == "wrong":
            payload["aud"] = "evil-audience"
        elif aud == "empty":
            payload["aud"] = ""
        if iss == "correct":
            payload["iss"] = JWT_ISSUER
        elif iss == "wrong":
            payload["iss"] = "evil-issuer"
        elif iss == "empty":
            payload["iss"] = ""
        token = pyjwt.encode(payload, key, algorithm="HS256")
        expected_ok = (
            aud == "correct"
            and iss == "correct"
            and exp_offset_hours > 0
            and key_kind == "correct"
        )
        result = verify_token(token)
        assert (result is not None) is expected_ok
        if expected_ok:
            assert result["user_id"] == user_id and result["username"] == username

    @settings(max_examples=60, deadline=None)
    @given(
        user_id=st.integers(min_value=1, max_value=10**6),
        pos=st.integers(min_value=0, max_value=40),
        truncate=st.integers(min_value=1, max_value=12),
    )
    def test_tampered_or_truncated_tokens_rejected(self, user_id, pos, truncate):
        token = create_token(user_id=user_id, username="victim")
        parts = token.split(".")
        assert len(parts) == 3
        sig = parts[2]
        idx = pos % max(1, len(sig) - 1)  # avoid last char (padding bits may be ignored)
        flipped = "A" if sig[idx] != "A" else "B"
        tampered = ".".join([parts[0], parts[1], sig[:idx] + flipped + sig[idx + 1 :]])
        assert verify_token(tampered) is None
        assert verify_token(token[:-truncate]) is None
        # original untouched token still verifies (no state corruption)
        assert verify_token(token) is not None

    @settings(max_examples=40, deadline=None)
    @given(hours=st.integers(min_value=-500, max_value=-1))
    def test_expired_tokens_rejected(self, hours):
        token = create_token(user_id=7, username="ghost", expires_hours=hours)
        assert verify_token(token) is None


# ---------------------------------------------------------------------------
# BUG-24 (6001259 / #7): encryption fail-closed for all inputs
# ---------------------------------------------------------------------------
class TestBug24EncryptionFailClosed:
    @settings(max_examples=60, deadline=None)
    @given(text=st.text(min_size=1, max_size=120))
    def test_roundtrip_and_ciphertext_differs(self, text):
        assume(Config.SECRET_KEY)
        ciphertext = encrypt_value(text)
        assert ciphertext != text
        assert decrypt_value(ciphertext) == text

    @settings(max_examples=50, deadline=None)
    @given(
        secret=st.text(
            alphabet="abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789",
            min_size=16,
            max_size=40,
        )
    )
    def test_secret_not_in_ciphertext(self, secret):
        assume(Config.SECRET_KEY)
        assert secret not in encrypt_value(secret)

    @settings(max_examples=60, deadline=None)
    @given(garbage=st.text(min_size=1, max_size=80))
    def test_garbage_ciphertext_raises_never_returns_input(self, garbage):
        with pytest.raises(ValueError):
            decrypt_value(garbage)

    @settings(max_examples=50, deadline=None)
    @given(
        text=st.text(min_size=1, max_size=40),
        keep=st.integers(min_value=1, max_value=40),
    )
    def test_truncated_ciphertext_raises(self, text, keep):
        assume(Config.SECRET_KEY)
        ciphertext = encrypt_value(text)
        truncated = ciphertext[:keep]
        if truncated == ciphertext:
            return
        with pytest.raises(ValueError):
            decrypt_value(truncated)

    def test_missing_secret_key_fails_closed(self):
        import config.settings as settings_mod

        with patch.object(settings_mod.Config, "SECRET_KEY", None):
            with pytest.raises(RuntimeError):
                encrypt_value("plaintext-must-not-leak")
            with pytest.raises(RuntimeError):
                decrypt_value("anything")


# ---------------------------------------------------------------------------
# BUG-25 (0dc31b8 / #8, dfd1e37): CSRF Origin matrix, incl. referer suffix trick
# ---------------------------------------------------------------------------
_CSRF_VALIDATE = None


def _csrf_validate_fn():
    global _CSRF_VALIDATE
    if _CSRF_VALIDATE is None:
        from app import _validate_origin_for_state_change

        _CSRF_VALIDATE = _validate_origin_for_state_change
    return _CSRF_VALIDATE


class TestBug25CsrfOriginMatrix:
    @settings(max_examples=80, deadline=None)
    @given(
        method=st.sampled_from(["GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE"]),
        scenario=st.sampled_from(
            ["origin_ok", "origin_evil", "origin_suffix", "referer_ok", "referer_evil", "referer_suffix", "none"]
        ),
        track=st.sampled_from(["bearer", "cookie", "both", "none"]),
    )
    def test_origin_matrix(self, method, scenario, track):
        import app as app_module

        allowed = ["http://localhost:3000", "https://app.example.com"]
        headers = {}
        if scenario == "origin_ok":
            headers["Origin"] = allowed[0]
        elif scenario == "origin_evil":
            headers["Origin"] = "https://evil.example"
        elif scenario == "origin_suffix":
            headers["Origin"] = "http://localhost:3000.evil.example"
        elif scenario == "referer_ok":
            headers["Referer"] = allowed[1] + "/some/page?x=1"
        elif scenario == "referer_evil":
            headers["Referer"] = "https://evil.example/phish"
        elif scenario == "referer_suffix":
            headers["Referer"] = "http://localhost:3000.evil.example/phish"
        has_bearer = track in ("bearer", "both")
        has_cookie = track in ("cookie", "both")
        if has_bearer:
            headers["Authorization"] = "Bearer some-token"
        if has_cookie:
            headers["Cookie"] = f"{app_module.Config.AUTH_COOKIE_NAME}=some-token"

        if method in ("GET", "HEAD", "OPTIONS"):
            expected_blocked = False
        elif scenario in ("origin_ok", "referer_ok"):
            expected_blocked = False
        elif scenario in ("origin_evil", "origin_suffix", "referer_evil", "referer_suffix"):
            expected_blocked = True
        else:  # none: cookie-only track blocked, bearer/none pass to JWT layer
            expected_blocked = has_cookie and not has_bearer

        validate = _csrf_validate_fn()
        with (
            patch.object(app_module.Config, "ALLOWED_ORIGINS", allowed),
            _mini_app().test_request_context("/api/x", method=method, headers=headers),
        ):
            result = validate()
        if expected_blocked:
            assert result is not None and result[1] == 403
        else:
            assert result is None


# ---------------------------------------------------------------------------
# BUG-26 (1539804 / #168, 18f2608 / #165): websocket delivery state model
# ---------------------------------------------------------------------------
class WebSocketDeliveryStateMachine(RuleBasedStateMachine):
    """Model-based: send_to_user True iff an eligible (auth+subscribed) sid exists;
    ALERT broadcast only to authenticated non-excluded sids."""

    SIDS = ["s1", "s2", "s3", "s4"]
    USERS = ["u1", "u2"]

    def __init__(self):
        super().__init__()
        self.svc = WebSocketService()
        self.svc.socketio = MagicMock()
        self.model: dict[str, dict] = {}

    def _drop(self, sid):
        old = self.model.pop(sid, None)
        self.svc.connections.pop(sid, None)
        if old and old["user_id"] is not None:
            bucket = self.svc.user_connections.get(old["user_id"])
            if bucket is not None:
                bucket.discard(sid)
                if not bucket:
                    self.svc.user_connections.pop(old["user_id"], None)

    @rule(
        sid=st.sampled_from(SIDS),
        user_id=st.one_of(st.sampled_from(USERS), st.none()),
        auth=st.booleans(),
        subscribed=st.booleans(),
    )
    def connect(self, sid, user_id, auth, subscribed):
        self._drop(sid)
        rooms = set()
        if auth and user_id and subscribed:
            rooms.add(self.svc._get_room_name(RoomType.USER, user_id))
        conn = ConnectionInfo(sid=sid, user_id=user_id, username="n", is_authenticated=auth, rooms=rooms)
        self.svc.connections[sid] = conn
        self.model[sid] = {"user_id": user_id, "auth": auth, "rooms": set(rooms)}
        if auth and user_id:
            self.svc.user_connections.setdefault(user_id, set()).add(sid)

    @rule(sid=st.sampled_from(SIDS))
    def disconnect(self, sid):
        self._drop(sid)

    def _eligible(self, user_id):
        room = self.svc._get_room_name(RoomType.USER, user_id)
        return any(
            m["auth"] and m["user_id"] == user_id and room in m["rooms"]
            for m in self.model.values()
        )

    @rule(user_id=st.sampled_from(USERS + ["ghost"]))
    def send_to_user(self, user_id):
        self.svc.socketio.emit.reset_mock()
        msg = WebSocketMessage(id="m", type=MessageType.ALERT, title="t", content="c")
        result = self.svc.send_to_user(user_id, msg)
        expected = self._eligible(user_id)
        assert result is expected
        if expected:
            self.svc.socketio.emit.assert_called_once()
            assert self.svc.socketio.emit.call_args.kwargs.get("room") == f"user:{user_id}"
        else:
            self.svc.socketio.emit.assert_not_called()

    @rule(exclude=st.one_of(st.sampled_from(SIDS), st.none()))
    def broadcast_alert(self, exclude):
        self.svc.socketio.emit.reset_mock()
        msg = WebSocketMessage(id="m", type=MessageType.ALERT, title="t", content="c")
        result = self.svc.broadcast(msg, exclude_sids=[exclude] if exclude else [])
        expected_sids = {
            sid for sid, m in self.model.items() if m["auth"] and sid != exclude
        }
        assert result is bool(expected_sids)
        emitted_to = {
            call.kwargs.get("to") for call in self.svc.socketio.emit.call_args_list
        }
        assert emitted_to == (expected_sids if expected_sids else set())

    @invariant()
    def registry_consistency(self):
        for sid, conn in self.svc.connections.items():
            if conn.user_id is not None:
                assert sid in self.svc.user_connections.get(conn.user_id, set()) or not conn.is_authenticated
        for user_id, sids in self.svc.user_connections.items():
            for sid in sids:
                assert sid in self.model and self.model[sid]["user_id"] == user_id


TestBug26WebSocketDelivery = WebSocketDeliveryStateMachine.TestCase
TestBug26WebSocketDelivery.settings = settings(
    max_examples=25, stateful_step_count=30, deadline=None
)


# ---------------------------------------------------------------------------
# BUG-27 (f323547 / #169, #164): reserved names + canonical login identity
# ---------------------------------------------------------------------------
def _case_variant(base: str, mask: int) -> str:
    return "".join(ch.upper() if (mask >> i) & 1 else ch.lower() for i, ch in enumerate(base))


class TestBug27AdminNameBoundaries:
    @settings(max_examples=80, deadline=None)
    @given(
        base=st.sampled_from(["admin", "root", "alice", "boss1"]),
        mask=st.integers(min_value=0, max_value=31),
        prefix=st.sampled_from(["", " ", "\t", "  "]),
        suffix=st.sampled_from(["", " ", "\n", "_2", "x"]),
    )
    def test_register_rejected_iff_normalized_reserved(self, base, mask, prefix, suffix):
        import services.auth_service as auth_mod

        svc = auth_mod.AuthService()
        svc.user_repo = MagicMock()
        svc.user_repo.find_by_username.return_value = None
        candidate = f"{prefix}{_case_variant(base, mask)}{suffix}"
        reserved = {"admin", "root"}
        expected_reserved = candidate.strip().casefold() in reserved
        with (
            patch.object(auth_mod.Config, "ADMIN_USERS", set(reserved)),
            patch.object(auth_mod, "check_password_strength", return_value={"valid": True, "suggestions": []}),
            patch.object(auth_mod, "hash_password", return_value="hashed"),
        ):
            ok, msg = svc.register(candidate, "pw", "pw")
        assert ok is (not expected_reserved)
        if expected_reserved:
            assert svc.user_repo.create.call_count == 0
        else:
            assert svc.user_repo.create.call_count == 1

    @settings(max_examples=60, deadline=None)
    @given(
        stored=st.text(alphabet="abcXYZ_019", min_size=3, max_size=12),
        mask=st.integers(min_value=0, max_value=255),
        admin_set_kind=st.sampled_from(["exact", "variant_only", "absent"]),
    )
    def test_login_authorizes_stored_identity_only(self, stored, mask, admin_set_kind):
        import services.auth_service as auth_mod

        variant = _case_variant(stored, mask)  # MySQL CI collation may return row for any variant
        if admin_set_kind == "exact":
            admin_users = {stored}
        elif admin_set_kind == "variant_only":
            admin_users = {variant} if variant != stored else {"someone-else"}
        else:
            admin_users = {"someone-else"}
        svc = auth_mod.AuthService()
        svc.user_repo = MagicMock()
        svc.user_repo.find_by_username.return_value = {
            "id": 42,
            "username": stored,
            "password": "stored-hash",
            "create_time": "",
        }
        from utils import login_lockout

        ip = f"10.27.{abs(hash(stored)) % 250}.1"
        memory_cache.delete(login_lockout._lock_key(stored, ip))
        memory_cache.delete(login_lockout._fail_key(stored, ip))
        with (
            patch.object(auth_mod.Config, "ADMIN_USERS", set(admin_users)),
            patch.object(auth_mod, "verify_password", return_value=True),
        ):
            ok, _msg, data = svc.login(variant, "pw", ip)
        assert ok is True
        assert data["user"]["username"] == stored
        assert data["user"]["is_admin"] is (stored in admin_users)
        payload = verify_token(data["token"])
        assert payload is not None and payload["username"] == stored

    @settings(max_examples=80, deadline=None)
    @given(
        username=st.text(max_size=30),
        password=st.text(max_size=40),
    )
    def test_validate_admin_credentials_iff(self, username, password):
        def username_ok(u: str) -> bool:
            if u != u.strip():
                return False
            stripped = u.strip()
            return (
                3 <= len(stripped) <= 20
                and re.fullmatch(r"[a-zA-Z0-9_一-龥]+", stripped) is not None
            )

        def password_ok(p: str) -> bool:
            return (
                15 <= len(p) <= 32
                and len(p.encode("utf-8")) <= 72
                and p == p.strip()
            )

        try:
            validate_admin_credentials(username, password)
            raised = False
        except ValueError:
            raised = True
        assert raised is not (username_ok(username) and password_ok(password))


# ---------------------------------------------------------------------------
# BUG-28 (ca0b552 / #10): SQL placeholder scanner vs independent oracle
# ---------------------------------------------------------------------------
def _scanner_oracle(sql: str, params: list):
    """Reference tokenizer written from the documented contract."""
    out = []
    named = {}
    count = 0
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch in ("'", '"'):
            quote = ch
            out.append(ch)
            i += 1
            while i < n:
                c = sql[i]
                out.append(c)
                if c == "\\" and i + 1 < n:
                    out.append(sql[i + 1])
                    i += 2
                    continue
                if c == quote:
                    if quote == "'" and i + 1 < n and sql[i + 1] == "'":
                        out.append(sql[i + 1])
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            continue
        if ch == "%" and i + 1 < n and sql[i + 1] == "%":
            out.append("%%")
            i += 2
            continue
        if ch == "%" and i + 1 < n and sql[i + 1] == "s":
            if count >= len(params):
                raise ValueError("mismatch")
            out.append(f":p{count}")
            named[f"p{count}"] = params[count]
            count += 1
            i += 2
            continue
        out.append(ch)
        i += 1
    if count != len(params):
        raise ValueError("mismatch")
    return "".join(out), named


_SQL_FRAGMENTS = [
    "SELECT a FROM t WHERE b=",
    "%s",
    " AND c=",
    "'%s'",
    "'it''s %s'",
    r"'a\'%s'",
    '"col%s"',
    "%%",
    "%",
    "x%sy",
    "'unterminated %s",
    '"unterminated %s',
    "''",
    "'a\\'",
    "100",
    "%d",
    " ",
]


class TestBug28SqlPlaceholderScanner:
    @settings(max_examples=120, deadline=None)
    @given(
        fragments=st.lists(st.sampled_from(_SQL_FRAGMENTS), max_size=8),
        nparams=st.integers(min_value=0, max_value=4),
    )
    def test_scanner_matches_oracle(self, fragments, nparams):
        sql = "".join(fragments)
        params = list(range(nparams))
        try:
            expected_sql, expected_named = _scanner_oracle(sql, params)
            expected_raises = False
        except ValueError:
            expected_raises = True
        if expected_raises:
            with pytest.raises(ValueError):
                _build_named_params(sql, params)
        else:
            out_sql, out_named = _build_named_params(sql, params)
            assert out_sql == expected_sql
            assert out_named == expected_named


# ---------------------------------------------------------------------------
# BUG-29 (5ca4316 / #11, 91992f4 / #15): request helpers + safe redirect
# ---------------------------------------------------------------------------
class TestBug29RequestValidationHelpers:
    @settings(max_examples=80, deadline=None)
    @given(
        raw=st.text(max_size=16),
        default=st.integers(min_value=-100, max_value=1000),
        lo=st.integers(min_value=-500, max_value=100),
        hi=st.integers(min_value=0, max_value=2000),
    )
    def test_get_int_arg_clamped(self, raw, default, lo, hi):
        assume(lo <= hi)
        with _mini_app().test_request_context("/", query_string={"n": raw}):
            result = get_int_arg("n", default, min_value=lo, max_value=hi)
        try:
            parsed = int(raw)
        except ValueError:
            parsed = default
        assert result == max(lo, min(parsed, hi))

    @settings(max_examples=80, deadline=None)
    @given(
        value=st.one_of(
            st.text(max_size=20),
            st.integers(max_value=10**12),
            st.floats(max_value=1e12, min_value=-1e12),
            st.booleans(),
            st.none(),
            st.lists(st.integers(max_value=9), max_size=4),
            st.dictionaries(st.text(max_size=3), st.integers(max_value=9), max_size=2),
        ),
        max_length=st.integers(min_value=0, max_value=20),
        default=st.text(alphabet="ab-", max_size=4),
    )
    def test_get_bounded_str_contract(self, value, max_length, default):
        result = get_bounded_str(value, max_length=max_length, default=default)
        if isinstance(value, bool) or not isinstance(value, (str, int, float)):
            assert result == default
        else:
            expected = str(value).strip()[:max_length]
            assert result == expected
            assert len(result) <= max_length

    @settings(max_examples=60, deadline=None)
    @given(value=st.text(max_size=60), max_length=st.integers(min_value=0, max_value=30))
    def test_sanitize_text_escapes_html(self, value, max_length):
        result = sanitize_text(value, max_length=max_length)
        for raw in ("<", ">", '"'):
            assert raw not in result
        assert "'" not in result.replace("&#x27;", "")

    @settings(max_examples=80, deadline=None)
    @given(
        value=st.one_of(st.text(max_size=80), st.integers(max_value=10**6), st.none(), st.booleans())
    )
    def test_is_valid_article_id_iff(self, value):
        expected = isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value) is not None
        assert is_valid_article_id(value) is expected

    @settings(max_examples=80, deadline=None)
    @given(raw=st.one_of(st.text(max_size=40), st.none()))
    def test_safe_redirect_url_iff(self, raw):
        from views.user.user import _safe_redirect_url

        result = _safe_redirect_url(raw, default="/home")
        if raw and raw.startswith("/") and not raw.startswith("//") and "\\" not in raw:
            assert result == raw
        else:
            assert result == "/home"


# ---------------------------------------------------------------------------
# BUG-30 (2470e4b / #14): LRUCache model-based state machine
# ---------------------------------------------------------------------------
class LruCacheStateMachine(RuleBasedStateMachine):
    """Oracle: OrderedDict LRU over live entries (ttl far-future);
    get refreshes recency; set of existing key refreshes; new key at
    capacity evicts the LRU entry. Expired-entry slot occupancy is covered
    by the deterministic tests below (sweep timing is amortized)."""

    KEYS = ["k1", "k2", "k3", "k4", "k5", "k6"]

    def __init__(self):
        super().__init__()
        from collections import OrderedDict

        self.cache = LRUCache(max_size=4, default_ttl=3600)
        self.model: OrderedDict[str, int] = OrderedDict()

    @rule(key=st.sampled_from(KEYS), value=st.integers(min_value=0, max_value=10**6))
    def set_value(self, key, value):
        self.cache.set(key, value, ttl=3600)
        if key in self.model:
            del self.model[key]
        elif len(self.model) >= 4:
            self.model.popitem(last=False)
        self.model[key] = value

    @rule(key=st.sampled_from(KEYS))
    def get_value(self, key):
        result = self.cache.get(key)
        if key in self.model:
            assert result == self.model[key]
            self.model.move_to_end(key)
        else:
            assert result is None

    @rule(key=st.sampled_from(KEYS))
    def delete_value(self, key):
        existed_impl = self.cache.delete(key)
        assert existed_impl is (key in self.model)
        self.model.pop(key, None)

    @invariant()
    def size_bounded(self):
        assert self.cache.size() <= 4
        assert dict(self.cache.cache) == dict(self.model)


class TestBug30LruCacheExpiry:
    def test_expired_entry_never_returned(self):
        cache = LRUCache(max_size=4, default_ttl=3600)
        cache.set("a", 1, ttl=-1)
        assert cache.get("a") is None
        assert "a" not in cache.cache  # expired entry removed on access

    def test_expired_slot_evicted_first_at_capacity(self):
        cache = LRUCache(max_size=2, default_ttl=3600)
        cache.set("old-expired", 1, ttl=-1)
        cache.set("live", 2, ttl=3600)
        cache.set("new", 3, ttl=3600)  # at capacity: LRU slot (the expired one) evicted
        assert cache.get("live") == 2
        assert cache.get("new") == 3
        assert cache.get("old-expired") is None

    def test_zero_ttl_expires_immediately(self):
        cache = LRUCache(max_size=4, default_ttl=3600)
        cache.set("z", 9, ttl=0)
        # ttl=0 与默认值的区分（set 的 ttl=None 才走默认）：0 秒即到期。
        # _is_expired 用 > 比较，同一时间片内可能误命中，故等过期边界后断言。
        import time as _time

        _time.sleep(0.02)
        assert cache.get("z") is None


TestBug30LruCache = LruCacheStateMachine.TestCase
TestBug30LruCache.settings = settings(max_examples=25, stateful_step_count=40, deadline=None)


# ---------------------------------------------------------------------------
# BUG-31 (6001259 / #7): sanitize_dict top-level sensitive keys
# ---------------------------------------------------------------------------
class TestBug31SanitizeDict:
    @settings(max_examples=60, deadline=None)
    @given(
        secret=st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789", min_size=12, max_size=32),
        key=st.sampled_from(["password", "PASSWORD", "Password", "pwd", "email", "phone", "id_card", "note"]),
    )
    def test_sensitive_top_level_keys_masked_others_preserved(self, secret, key):
        assume(secret.lower() not in ("password", "email", "phone", "id_card"))
        digits = "".join(c for c in secret if c.isdigit())
        if key.lower() == "email":
            value = f"{secret}@example.com"
        elif key.lower() == "phone":
            assume(len(digits) >= 9)
            value = "13" + digits[:9]
        elif key.lower() == "id_card":
            assume(len(digits) >= 18)
            value = digits[:18]
        else:
            value = secret
        data = {key: value, "remark_text": "keep-me", "count": 3}
        out = LogSanitizer.sanitize_dict(data)
        assert out["remark_text"] == "keep-me" and out["count"] == 3
        assert data[key] == value  # original untouched
        if key.lower() in ("password", "pwd"):
            assert out[key] == "******"
            assert secret not in str(out)
        elif key.lower() in ("email", "phone", "id_card"):
            # 仅当值符合对应类型格式时才脱敏（sanitize_* 按模式替换，原文不匹配则透传）
            assert out[key] != value
            assert "***" in out[key]
        else:
            assert out[key] == value


# ---------------------------------------------------------------------------
# BUG-32 structural: 405 envelope, alembic head, dialect SQL scan, env/CI parity,
# index identifier, account_sql, bench toolchain, documented-paths extraction
# ---------------------------------------------------------------------------
class TestBug32StructuralInvariants:
    def test_wrong_method_on_api_routes_returns_json_405(self, app):
        """405（或先行鉴权的 401）都必须是 JSON envelope 且 code==status，永不 HTML。

        部分路径被全局 catch-all 兜底时鉴权中间件先行返回 401，这是既有
        「先鉴权」设计，不算契约破坏；契约本体是错误形态统一。
        """
        client = app.test_client()
        checked = 0
        saw_405 = 0
        for route_rule in app.url_map.iter_rules():
            if route_rule.arguments or not route_rule.rule.startswith("/api/"):
                continue
            for method in ("POST", "PUT", "PATCH", "DELETE"):
                if method not in route_rule.methods:
                    resp = client.open(route_rule.rule, method=method)
                    assert resp.status_code in (401, 405), (
                        route_rule.rule,
                        method,
                        resp.status_code,
                    )
                    body = resp.get_json()
                    assert body is not None and body["code"] == resp.status_code
                    if resp.status_code == 405:
                        saw_405 += 1
                    checked += 1
                    break
            if checked >= 12:
                break
        assert checked >= 5
        assert saw_405 >= 1  # 405 handler 本身必须真实触发至少一次（防整表皆 401 假绿）

    def test_alembic_single_head_no_dangling(self):
        revisions = {}
        downs = set()
        for path in sorted((PROJECT_ROOT / "alembic" / "versions").glob("*.py")):
            tree = ast.parse(path.read_text())
            fields = {}
            for node in tree.body:
                if isinstance(node, ast.Assign) and len(node.targets) == 1:
                    target = node.targets[0]
                    if isinstance(target, ast.Name) and target.id in ("revision", "down_revision"):
                        fields[target.id] = ast.literal_eval(node.value)
            rev = fields.get("revision")
            assert isinstance(rev, str), path
            revisions[rev] = path
            down = fields.get("down_revision")
            if isinstance(down, (list, tuple)):
                downs.update(down)
            elif down is not None:
                downs.add(down)
        assert downs <= set(revisions), f"dangling down_revision: {downs - set(revisions)}"
        heads = set(revisions) - downs
        assert len(heads) == 1, f"expected single alembic head, got {heads}"

    def test_no_mysql_dialect_now_in_src(self):
        hits = []
        for path in (PROJECT_ROOT / "src").rglob("*.py"):
            text = path.read_text(errors="ignore")
            if "NOW()" in text:
                hits.append(str(path.relative_to(PROJECT_ROOT)))
        assert hits == []

    def test_compose_vars_subset_of_env_example(self):
        compose = (PROJECT_ROOT / "docker-compose.yml").read_text()
        template = (PROJECT_ROOT / ".env.example").read_text()
        compose_vars = set(re.findall(r"\$\{([A-Za-z_][A-Za-z0-9_]*)", compose))
        template_keys = set(re.findall(r"^([A-Za-z_][A-Za-z0-9_]*)=", template, re.M))
        assert compose_vars <= template_keys, compose_vars - template_keys
        # the two keys found drifted by the audit (defaults must match code/compose)
        assert "NLP_BACKEND_TIMEOUT=20" in template
        assert "COMPOSE_REQUIRE_SERVICE_TOKENS=" in template

    def test_ci_backend_fast_cov_gate_present(self):
        ci = (PROJECT_ROOT / ".github" / "workflows" / "ci.yml").read_text()
        assert "--cov=src" in ci
        for key in ("SECRET_KEY", "JWT_SECRET_KEY", "ALLOWED_ORIGINS", "ADMIN_USERS"):
            assert key in ci

    def test_yaml_imports_require_pyyaml_in_ci_deps(self):
        uses_yaml = False
        for base in (PROJECT_ROOT / "tests", PROJECT_ROOT / "scripts"):
            for path in base.glob("*.py"):
                if re.search(r"^\s*(import yaml|from yaml)\b", path.read_text(errors="ignore"), re.M):
                    uses_yaml = True
        if uses_yaml:
            ci_deps = (PROJECT_ROOT / "requirements" / "requirements-ci.txt").read_text()
            assert "PyYAML" in ci_deps or "pyyaml" in ci_deps.lower()


class TestBug32IndexIdentifierSafety:
    @settings(max_examples=60, deadline=None)
    @given(
        column=st.text(min_size=1, max_size=25),
        data_type=st.sampled_from(["text", "mediumtext", "blob"]),
    )
    def test_unsafe_identifier_rejected_for_text_columns(self, column, data_type):
        import importlib.util as _iu

        spec = _iu.spec_from_file_location(
            "repo_alembic_index_helpers2", PROJECT_ROOT / "alembic" / "index_helpers.py"
        )
        mod = _iu.module_from_spec(spec)
        spec.loader.exec_module(mod)
        fake_conn = MagicMock()
        fake_conn.dialect.name = "mysql"
        fake_conn.execute.return_value.fetchall.return_value = [(column, data_type)]
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", column):
            result = mod.mysql_index_columns(fake_conn, "t", [column])
            assert str(result[0]) == f"{column}(100)"
        else:
            with pytest.raises(ValueError):
                mod.mysql_index_columns(fake_conn, "t", [column])


class TestBug32AccountSql:
    @settings(max_examples=60, deadline=None)
    @given(
        user=st.text(min_size=1, max_size=40),
        database=st.text(min_size=1, max_size=70),
        password=st.text(min_size=1, max_size=70),
    )
    def test_account_sql_rejects_or_is_well_formed(self, user, database, password):
        spec = importlib.util.spec_from_file_location(
            "migrate_account", PROJECT_ROOT / "scripts" / "migrate_compose_mysql_account.py"
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        valid = (
            re.fullmatch(r"[A-Za-z0-9_]{1,32}", user) is not None
            and user.lower() != "root"
            and re.fullmatch(r"[A-Za-z0-9]{1,64}", database) is not None
            and database.lower() not in {"mysql", "sys", "information_schema", "performance_schema"}
            and re.fullmatch(r"[0-9a-fA-F]{32,}", password) is not None
        )
        if valid:
            sql = mod.account_sql(user, database, password)
            assert sql.count(password) == 2
            assert sql.count(";") == 3
            assert f"'{user}'@'%'" in sql
            assert f"`{database}`" in sql
            assert len(sql.strip().splitlines()) == 3
        else:
            with pytest.raises(mod.MigrationError):
                mod.account_sql(user, database, password)


class TestBug32BenchToolchain:
    @settings(max_examples=40, deadline=None)
    @given(
        layout=st.dictionaries(
            st.sampled_from(["rust/rust-toolchain.toml", "rust/toolchain.toml", "rust-toolchain.toml"]),
            st.one_of(
                st.none(),
                st.text(alphabet="abc019.-", min_size=1, max_size=12),
            ),
            max_size=3,
        )
    )
    def test_declared_toolchain_precedence(self, layout):
        spec = importlib.util.spec_from_file_location("bench_dedup", PROJECT_ROOT / "scripts" / "bench_dedup.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        candidates = ["rust/rust-toolchain.toml", "rust/toolchain.toml", "rust-toolchain.toml"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel, channel in layout.items():
                target = root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                if channel is None:
                    target.write_text("[toolchain]\n")
                else:
                    target.write_text(f'[toolchain]\nchannel = "{channel}"\n')
            mod.PROJECT_ROOT = root
            result = mod._declared_toolchain()
        expected = "unpinned"
        for rel in candidates:
            if layout.get(rel):
                expected = layout[rel]
                break
        assert result == expected


class TestBug32DocumentedPathsExtraction:
    @settings(max_examples=60, deadline=None)
    @given(
        suffix=st.sampled_from(["", ":12", ":12-40", "::my_func", ":MySymbol", ":func_name"]),
        path=st.sampled_from(["src/app.py", "docs/API.md", "a/b/c.py"]),
    )
    def test_path_token_suffixes_normalized(self, path, suffix):
        spec = importlib.util.spec_from_file_location(
            "check_documented_paths", PROJECT_ROOT / "scripts" / "check_documented_paths.py"
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        text = f"see `{path}{suffix}` and `plain` here"
        assert path in mod.extract_potential_paths(text)
        for doc in mod.DOC_FILES:
            assert (PROJECT_ROOT / doc).exists(), doc
