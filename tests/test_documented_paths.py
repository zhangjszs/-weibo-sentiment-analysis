"""Tests for scripts/check_documented_paths.py.

Verifies that the checker can detect a deliberately wrong path and passes
when all documented paths exist.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Ensure the scripts directory is importable.
sys.path.insert(0, str(PROJECT_ROOT / "scripts"))

from check_documented_paths import (  # noqa: E402
    check_document,
    extract_potential_paths,
)


def test_extract_potential_paths_finds_backtick_paths():
    text = "See `src/app.py` and `docs/API.md` for details."
    paths = extract_potential_paths(text)
    assert "src/app.py" in paths
    assert "docs/API.md" in paths


def test_extract_potential_paths_ignores_urls():
    text = "Visit `https://example.com/path` and `src/app.py`."
    paths = extract_potential_paths(text)
    assert "https://example.com/path" not in paths
    assert "src/app.py" in paths


def test_extract_potential_paths_ignores_camelcase():
    text = "Use `SentimentService` from `src/services/sentiment_service.py`."
    paths = extract_potential_paths(text)
    assert "SentimentService" not in paths
    assert "src/services/sentiment_service.py" in paths


def test_extract_potential_paths_normalizes_line_refs():
    """`file.py:12` / `file.py:12-34` 应归一化为文件本身（#50）。"""
    text = "Logic at `src/app.py:302-327` and single line `frontend/vite.config.js:33`."
    paths = extract_potential_paths(text)
    assert "src/app.py" in paths
    assert "frontend/vite.config.js" in paths
    assert "src/app.py:302-327" not in paths
    assert "frontend/vite.config.js:33" not in paths


def test_extract_potential_paths_ignores_route_patterns_with_params():
    """带 <param> 占位符的路由模式不是文件路径（#50）。"""
    text = "Endpoints: `/api/<path>` and legacy alias `/getAllData/<path>`."
    paths = extract_potential_paths(text)
    assert "/api/<path>" not in paths
    assert "/getAllData/<path>" not in paths


def test_check_document_reports_missing_line_ref_file(tmp_path):
    """负例：带行号的引用指向不存在的文件时仍要报出（归一化后校验）。"""
    doc = tmp_path / "test.md"
    doc.write_text("Missing: `definitely/not/real_98765.py:10-20`.\n", encoding="utf-8")
    missing = check_document(doc)
    assert "definitely/not/real_98765.py" in missing


def test_check_document_reports_missing(tmp_path):
    """A document referencing a non-existent path should report it missing."""
    doc = tmp_path / "test.md"
    doc.write_text("This file does not exist: `definitely/not/a/real/file_12345.py`.\n", encoding="utf-8")
    missing = check_document(doc)
    assert "definitely/not/a/real/file_12345.py" in missing


def test_check_document_passes_for_existing(tmp_path):
    """A document referencing only existing paths should report nothing missing."""
    real_file = tmp_path / "real_file.txt"
    real_file.write_text("hello", encoding="utf-8")
    doc = tmp_path / "test.md"
    doc.write_text(f"Real file: `{real_file.relative_to(tmp_path)}`.\n", encoding="utf-8")
    missing = check_document(doc)
    assert missing == []


def test_main_exits_zero_when_all_paths_exist(tmp_path, monkeypatch):
    """main() should exit 0 when PROJECT_ROOT has no scanned docs at all."""
    import check_documented_paths as cdp

    monkeypatch.setattr(cdp, "PROJECT_ROOT", tmp_path)
    # The script scans fixed doc names; in a clean temp dir none exist,
    # so check_document returns [] for each and main exits 0.
    assert cdp.main([]) == 0


def test_main_exits_nonzero_when_path_missing(tmp_path, monkeypatch, capsys):
    """main() should exit 1 when a scanned document references a missing path."""
    import check_documented_paths as cdp

    # Create a README.md with a bad path in the temp project root.
    readme = tmp_path / "README.md"
    readme.write_text("Bad path: `no/such/file_99999.xyz`.\n", encoding="utf-8")
    monkeypatch.setattr(cdp, "PROJECT_ROOT", tmp_path)
    assert cdp.main([]) == 1
    captured = capsys.readouterr()
    assert "no/such/file_99999.xyz" in captured.out


def test_check_document_reports_broken_markdown_link(tmp_path):
    """Relative Markdown links targeting missing files must be flagged."""
    doc = tmp_path / "guide.md"
    doc.write_text("See [missing doc](does-not-exist.md#section).\n", encoding="utf-8")
    missing = check_document(doc)
    assert any("does-not-exist.md" in item for item in missing)


def test_check_document_accepts_valid_markdown_link(tmp_path):
    """Relative Markdown links targeting existing files (with anchor) pass."""
    target = tmp_path / "other.md"
    target.write_text("# Heading\n", encoding="utf-8")
    doc = tmp_path / "guide.md"
    doc.write_text("See [other](other.md#heading) and [web](https://example.com).\n", encoding="utf-8")
    assert check_document(doc) == []


def test_check_document_rejects_local_file_url(tmp_path):
    """Hardcoded machine-local file:/// links must be rejected."""
    doc = tmp_path / "guide.md"
    doc.write_text("Broken [local](file:///d:/coding/app.py).\n", encoding="utf-8")
    missing = check_document(doc)
    assert any("disallowed local link" in item for item in missing)


def test_src_has_no_runtime_sql_archive_references():
    """ADR 0003: src/ must not reference archived docs/database/*.sql or init_database.sql."""
    import re

    pattern = re.compile(r"database/[^/\s]+\.sql|init_database\.sql")
    src_dir = PROJECT_ROOT / "src"
    hits = []
    for py_file in sorted(src_dir.rglob("*.py")):
        text = py_file.read_text(encoding="utf-8", errors="ignore")
        if pattern.search(text):
            hits.append(py_file.relative_to(PROJECT_ROOT).as_posix())
    assert hits == [], f"ADR 0003 violation: SQL archive referenced in {hits}"


def test_append_api_refuses_duplicate_append(tmp_path, capsys):
    """scripts/append_api.py must fail closed when sections already exist in API.md."""
    import importlib.util

    script_path = PROJECT_ROOT / "scripts" / "append_api.py"
    spec = importlib.util.spec_from_file_location("append_api_mod", script_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    api_doc = tmp_path / "API.md"
    api_doc.write_text("# API\n\n## 预警管理（/api/alert）\n", encoding="utf-8")
    before = api_doc.read_text(encoding="utf-8")

    exit_code = mod.main(str(api_doc))
    captured = capsys.readouterr()

    assert exit_code == 1
    assert "Refusing to append" in captured.err
    assert api_doc.read_text(encoding="utf-8") == before
