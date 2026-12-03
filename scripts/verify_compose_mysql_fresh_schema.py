"""Verify the documented fresh bootstrap in a disposable, isolated Compose project."""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
ENV_NAMES = (
    "SECRET_KEY",
    "JWT_SECRET_KEY",
    "SPIDER_SERVICE_TOKEN",
    "NLP_SERVICE_TOKEN",
    "MYSQL_ROOT_PASSWORD",
    "MYSQL_PASSWORD",
    "REDIS_PASSWORD",
)
INDEXES = {
    "idx_article_content",
    "idx_comments_len",
    "idx_created_likes",
}
TYPE_SQL = """
SELECT DATA_TYPE FROM information_schema.columns
WHERE table_schema = DATABASE() AND table_name = 'user' AND column_name = 'create_time'
"""
INDEX_SQL = """
SELECT DISTINCT INDEX_NAME FROM information_schema.statistics
WHERE table_schema = DATABASE() AND table_name = 'article'
"""
QUERY = (
    'MYSQL_PWD="$MYSQL_PASSWORD" mysql --protocol=TCP -h 127.0.0.1 '
    '-u "$MYSQL_USER" -D "$MYSQL_DATABASE" -Nse "$1"'
)


def write_fixture(root: Path, destination: Path) -> None:
    source = yaml.safe_load((root / "docker-compose.yml").read_text(encoding="utf-8"))
    original = source["services"]
    mounts = [
        mount for mount in original["mysql"]["volumes"]
        if mount.endswith(":/docker-entrypoint-initdb.d/01-init.sql:ro")
    ]
    if len(mounts) != 1:
        raise RuntimeError("Expected one read-only fresh Compose initializer")
    initializer = (root / mounts[0].split(":", 1)[0]).resolve()
    if not initializer.is_relative_to(root) or not initializer.is_file():
        raise RuntimeError("Expected an in-repository fresh Compose initializer")

    # Never preserve fixed container names, host ports, user volumes or env files.
    mysql = {
        key: original["mysql"][key]
        for key in ("image", "environment", "entrypoint", "command", "healthcheck")
    }
    mysql["volumes"] = [
        "mysql_data:/var/lib/mysql",
        f"{initializer}:/docker-entrypoint-initdb.d/01-init.sql:ro",
    ]
    redis = {
        key: original["redis"][key]
        for key in ("image", "environment", "command", "healthcheck")
    }
    redis["volumes"] = ["redis_data:/data"]
    web = {
        "build": {**original["web"]["build"], "context": str(root)},
        "environment": original["web"]["environment"],
    }
    destination.write_text(
        json.dumps(
            {
                "services": {"mysql": mysql, "redis": redis, "web": web},
                "volumes": {"mysql_data": {}, "redis_data": {}},
                "networks": {"default": {"internal": True}},
            }
        ),
        encoding="utf-8",
    )


def verify() -> None:
    with tempfile.TemporaryDirectory(prefix="wb166-") as tmp:
        workdir = Path(tmp)
        fixture = workdir / "compose.json"
        config = workdir / "isolated.env"
        project = "wb166" + secrets.token_hex(8)
        write_fixture(ROOT, fixture)
        config.write_text(
            "".join(f"{key}={secrets.token_hex(24)}\n" for key in ENV_NAMES)
            + "MYSQL_USER=weibo_ci\nMYSQL_DATABASE=weibo_schema_ci\n",
            encoding="utf-8",
        )
        config.chmod(0o600)
        # Ignore ambient Compose/Docker target, credentials and project settings.
        env = {key: os.environ[key] for key in ("PATH", "HOME") if key in os.environ}
        base = [
            "docker", "compose", "--env-file", str(config), "--project-name",
            project, "--project-directory", str(workdir), "-f", str(fixture),
        ]

        def compose(*args: str, timeout: int = 240) -> str:
            result = subprocess.run(
                [*base, *args], env=env, cwd=workdir, capture_output=True,
                text=True, timeout=timeout, check=False,
            )
            if result.returncode:
                # Failure categories are safe to report; captured output can include env values.
                raise RuntimeError(f"Compose {args[0]} failed: exit {result.returncode}")
            return result.stdout.strip()

        def query(sql: str) -> str:
            return compose("exec", "-T", "mysql", "sh", "-ec", QUERY, "schema-check", sql)

        def migrate(*args: str) -> str:
            return compose("run", "--rm", "--no-deps", "-T", "web", "alembic", *args)

        try:
            compose("up", "-d", "--wait", "mysql", "redis")
            if query(TYPE_SQL) != "date" or query("SELECT COUNT(*) FROM `user`") != "0":
                raise RuntimeError("Expected initialized DATE column and no seeded accounts")
            if INDEXES & set(query(INDEX_SQL).splitlines()):
                raise RuntimeError("Expected the frozen initializer to lack the migration indexes")
            query("INSERT INTO `user` (create_time) VALUES ('2020-01-02')")
            print("Fresh Compose initializer verified", flush=True)
            compose("build", "web", timeout=1080)
            print("Web runtime image built", flush=True)
            migrate("upgrade", "head")
            heads = [line.split()[0] for line in migrate("heads").splitlines() if line]
            if len(heads) != 1 or query("SELECT version_num FROM alembic_version") != heads[0]:
                raise RuntimeError("MySQL schema did not reach exactly one Alembic head")
            if query(TYPE_SQL) != "datetime" or not INDEXES <= set(query(INDEX_SQL).splitlines()):
                raise RuntimeError("MySQL is missing the required DATETIME or indexes")
            if query("SELECT create_time FROM `user`") != "2020-01-02 00:00:00":
                raise RuntimeError("Synthetic date did not survive the migration")
            query("UPDATE `user` SET create_time = '2020-01-02 13:14:15'")
            migrate("upgrade", "head")
            if query("SELECT create_time FROM `user`") != "2020-01-02 13:14:15":
                raise RuntimeError("DATETIME failed to preserve time of day after a second run")
            print("Fresh Compose migration verified: Alembic head, DATETIME, and all 3 indexes")
        finally:
            compose("down", "--volumes", "--remove-orphans")


if __name__ == "__main__":
    verify()
