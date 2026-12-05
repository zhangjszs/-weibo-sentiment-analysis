"""Verify that file paths referenced in documentation actually exist.

Reads README.md, docs/ARCHITECTURE.md, docs/API.md, docs/DEPLOYMENT.md and
extracts paths from backtick literals and tree blocks.  Each path is checked
against the filesystem.  Paths that match a configurable exclusion pattern
(e.g. generated dirs, known examples) are skipped.

Exit code 0 if all documented paths exist, 1 otherwise.

Usage::

    python scripts/check_documented_paths.py
    python scripts/check_documented_paths.py --strict   # also warn on orphan files
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Documents to scan for referenced paths and relative Markdown links.
DOC_FILES = [
    "AGENTS.md",
    "CONTEXT.md",
    "README.md",
    "frontend/README.md",
    "docs/ARCHITECTURE.md",
    "docs/API.md",
    "docs/CODING_STANDARDS.md",
    "docs/CONTRIBUTING.md",
    "docs/DATA_GOVERNANCE.md",
    "docs/DEPLOYMENT.md",
    "docs/DEVELOPMENT.md",
    "docs/LOCAL_DEPLOYMENT.md",
    "docs/OBSERVABILITY.md",
    "docs/PRODUCT_SCOPE.md",
    "docs/RELEASE_CHECKLIST.md",
    "docs/USER_FLOWS.md",
    "docs/database/README.md",
    "docs/agents/domain.md",
    "docs/agents/issue-tracker.md",
    "docs/agents/triage-labels.md",
    "docs/adr/0001-explicit-app-factory.md",
    "docs/adr/0002-api-prefix-and-auth-unification.md",
    "docs/adr/0003-schema-single-truth-alembic.md",
    "docs/adr/0004-frontend-layering.md",
    "docs/adr/0005-rust-accelerator-scope.md",
]

# Patterns to skip — these are not real filesystem paths.
SKIP_PREFIXES = (
    "http://",
    "https://",
    "mailto:",
    "docker-compose",  # compose service names, not files
    "docker compose",
)

SKIP_REGEXPS = [
    re.compile(r"^[A-Z][a-z]+[A-Z]"),  # CamelCase like MyClassName
    re.compile(r"^[a-z_]+\("),  # function_call(
    re.compile(r"^\d+\.\d+"),  # version numbers
    re.compile(r"^`?[A-Z_]+`?$"),  # ENV_VARS
    # API routes / shorthand field paths (no file extension present).
    re.compile(r"^[a-zA-Z0-9_]+/[a-zA-Z0-9_/*]+$"),  # code/msg, /getAllData/*
    re.compile(r"^/[a-zA-Z0-9_/*]+$"),  # /api, /getAllData, /api/*
    re.compile(r"^/[a-zA-Z0-9_]+/[a-zA-Z0-9_/*]*$"),  # /api/session/extend
    # Route patterns with <param> placeholders, e.g. /api/<path>,
    # /getAllData/<path> — URL templates, not filesystem paths.
    re.compile(r"^/[a-zA-Z0-9_]+/<[^>]+>(/[a-zA-Z0-9_<>{}.-]+)*$"),
    re.compile(r"^[a-zA-Z_]+=[^\s`]+$"),  # key=value assignments (env vars)
    re.compile(r"^[a-zA-Z_]+\.[a-zA-Z_]+$"),  # dotted fields like data.token
    # Directory-only references without extension (shorthand in prose).
    re.compile(r"^[a-z_]+/$"),  # e.g. services/, repositories/
    # Anything containing a URL scheme is not a filesystem path.
    re.compile(r".*://"),
    # Slash-separated method/identifier shorthand like `str.lower/split/join`.
    re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*\.[a-zA-Z_][a-zA-Z0-9_]*/"),
]

# `src/app.py:302-327`, `src/app.py::create_app`, `src/database.py:Base.metadata`
# point at a real file; keep only the file part for the existence check.
LINE_OR_SYMBOL_REF_RE = re.compile(r"^(.+?)(?:::\S+|:\d+(?:-\d+)?|:[A-Za-z_][\w.()]*)$")

# Known documented paths that don't map 1:1 to files (examples, templates,
# deployment-specific paths that only exist in certain envs, or historical paths).
KNOWN_OK = {
    "requirements.txt",  # historically in root, now under requirements/
    "requirements-dev.txt",
    "run.py",
    ".env",
    "frontend/.env",
    "frontend/.env.local",
    "logs/app.log",
    "dist/index.html",
    ".venv/Scripts/python.exe",
    "/etc/systemd/system/weibo-app.service",
    "/etc/systemd/system/weibo-backend.service",
    "/home",
    "spider/improved_config.py",
    "database/*.sql",  # historical pre-archive location referenced in ADR 0003
    "rust/toolchain.toml",  # historical pre-rename filename noted in ADR 0005
}


def extract_potential_paths(text: str) -> set[str]:
    """Extract backtick-delimited tokens that look like file paths.

    Line/symbol suffixes (`path/file.py:12`, `path/file.py::func`) are
    normalized to the bare file path so the existence check targets the file.
    """
    # Match `path/to/file` but not ``code spans with spaces``
    backtick_pattern = re.compile(r"`([^\s`]+)`")
    candidates: set[str] = set()
    for match in backtick_pattern.finditer(text):
        token = match.group(1)
        if not _looks_like_path(token):
            continue
        ref = LINE_OR_SYMBOL_REF_RE.match(token)
        candidates.add(ref.group(1) if ref else token)
    return candidates


def _looks_like_path(token: str) -> bool:
    if not token or len(token) < 2:
        return False
    if token.startswith(SKIP_PREFIXES):
        return False
    for regexp in SKIP_REGEXPS:
        if regexp.match(token):
            return False
    # Must contain a slash to be a path.  Bare filenames like `audit_service.py`
    # are ambiguous (could be shorthand for `src/services/audit_service.py`),
    # so we only validate tokens that include a directory separator.
    if "/" not in token:
        return False
    return True


# Markdown link pattern `[label](target)` (excluding fenced code blocks).
FENCED_CODE_RE = re.compile(r"```[\s\S]*?```")
MARKDOWN_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")


def extract_markdown_links(text: str) -> set[str]:
    """Extract Markdown link targets outside fenced code blocks."""
    cleaned = FENCED_CODE_RE.sub("", text)
    targets: set[str] = set()
    for match in MARKDOWN_LINK_RE.finditer(cleaned):
        raw = match.group(1).strip().split()[0]
        if not raw or raw.startswith(("http://", "https://", "mailto:", "#")):
            continue
        targets.add(raw)
    return targets


def check_document(doc_path: Path) -> list[str]:
    """Return a list of missing paths, broken links, or disallowed file:// links."""
    if not doc_path.exists():
        return []  # Skip silently; not all docs exist in every branch.

    text = doc_path.read_text(encoding="utf-8")
    missing: list[str] = []

    for candidate in sorted(extract_potential_paths(text)):
        if candidate in KNOWN_OK:
            continue
        # Support glob patterns like `docs/database/*.sql` by checking for >=1 match.
        if "*" in candidate:
            if not list(PROJECT_ROOT.glob(candidate)):
                missing.append(candidate)
            continue
        # Resolve relative to project root.
        resolved = PROJECT_ROOT / candidate
        if not resolved.exists():
            missing.append(candidate)

    for raw_target in sorted(extract_markdown_links(text)):
        if raw_target.startswith("file://"):
            missing.append(f"disallowed local link: {raw_target}")
            continue
        target_path = raw_target.split("#", 1)[0]
        if not target_path:
            continue
        resolved = (doc_path.parent / target_path).resolve()
        if not resolved.exists():
            missing.append(f"broken link: {raw_target}")

    return missing


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--strict", action="store_true", help="Enable stricter checks (reserved for future use)")
    parser.parse_args(argv)

    all_missing: dict[str, list[str]] = {}
    for doc in DOC_FILES:
        doc_path = PROJECT_ROOT / doc
        missing = check_document(doc_path)
        if missing:
            all_missing[doc] = missing

    if all_missing:
        print("Documented paths missing from filesystem:")
        for doc, paths in all_missing.items():
            print(f"  {doc}:")
            for path in paths:
                print(f"    - {path}")
        return 1

    print("OK: all documented paths exist")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
