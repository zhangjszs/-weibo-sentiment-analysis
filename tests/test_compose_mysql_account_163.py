"""Offline regression: no Docker or MySQL instance is started."""

import importlib.util
import json
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

pytestmark = pytest.mark.unit


@pytest.fixture
def migration():
    path = Path(__file__).resolve().parents[1] / "scripts/migrate_compose_mysql_account.py"
    spec = importlib.util.spec_from_file_location("compose_mysql_account", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("existing", [False, True])
def test_provision_new_or_existing_dedicated_account(migration, monkeypatch, existing):
    password = "a" * 32
    config = json.dumps({"services": {"mysql": {"environment": {
        "MYSQL_USER": "app_user", "MYSQL_DATABASE": "wb", "MYSQL_PASSWORD": password,
        "MYSQL_ROOT_PASSWORD": "b" * 32,
    }}}})
    responses = [config, "wb", "%" if existing else ""]
    if existing:
        responses.append("GRANT USAGE ON *.* TO `app_user`@`%`\nGRANT ALL PRIVILEGES ON `wb`.* TO `app_user`@`%`")
    responses += ["", "1"]
    run = Mock(side_effect=responses)
    monkeypatch.setattr(migration, "run_checked", run)
    migration.migrate(["docker", "compose"], "old-root")
    command, kwargs = run.call_args_list[-2]
    assert "old-root" not in command[0] and password not in command[0]
    assert "CREATE USER IF NOT EXISTS 'app_user'@'%'" in kwargs["payload"]
    assert "ALTER USER 'app_user'@'%'" in kwargs["payload"]
    assert "GRANT ALL PRIVILEGES ON `wb`.*" in kwargs["payload"]
    assert "--protocol=TCP" in run.call_args_list[-1].args[0]


def test_existing_broad_grants_stop_before_changes(migration, monkeypatch):
    monkeypatch.setattr(migration, "target_config", lambda _: ("app", "wb", "a" * 32))
    client = Mock(side_effect=["wb", "%", "GRANT ALL PRIVILEGES ON *.* TO `app`@`%`"])
    monkeypatch.setattr(migration, "mysql", client)
    with pytest.raises(migration.MigrationError, match="人工审计"):
        migration.migrate(["docker", "compose"], "old-root")
    assert client.call_count == 3


def test_no_docker_error_is_not_success_or_secret_leak(migration, monkeypatch):
    monkeypatch.setattr(migration.subprocess, "run", Mock(return_value=subprocess.CompletedProcess(
        [], 1, stdout="", stderr="private credential should not appear"
    )))
    with pytest.raises(migration.MigrationError, match="退出码 1") as error:
        migration.run_checked(["docker", "compose", "exec"], stage="现有业务库检查")
    assert "private credential" not in str(error.value)


def test_no_wildcard_database_grant(migration, monkeypatch):
    env = {"MYSQL_USER": "app", "MYSQL_DATABASE": "wb_other", "MYSQL_PASSWORD": "a" * 32}
    monkeypatch.setattr(migration, "run_checked", lambda *a, **k: json.dumps({"services": {"mysql": {"environment": env}}}))
    with pytest.raises(migration.MigrationError, match="业务库名"):
        migration.target_config(["docker", "compose"])


def test_compose_script_and_docs_share_mysql_variables_and_defaults():
    import re

    repo_root = Path(__file__).resolve().parents[1]
    compose = (repo_root / "docker-compose.yml").read_text(encoding="utf-8")
    script = (repo_root / "scripts/migrate_compose_mysql_account.py").read_text(
        encoding="utf-8"
    )
    docs = (repo_root / "docs/DEPLOYMENT.md").read_text(encoding="utf-8")

    user_match = re.search(r"MYSQL_USER:\s*\$\{MYSQL_USER:-([^}]+)\}", compose)
    db_match = re.search(r"MYSQL_DATABASE:\s*\$\{MYSQL_DATABASE:-([^}]+)\}", compose)
    assert user_match is not None
    assert db_match is not None
    default_user = user_match.group(1)
    default_db = db_match.group(1)

    for var_name in ("MYSQL_USER", "MYSQL_DATABASE", "MYSQL_PASSWORD"):
        assert var_name in compose
        assert var_name in script
        assert var_name in docs

    assert "scripts/migrate_compose_mysql_account.py" in docs
    assert f"'{default_user}'@'%'" in docs
    assert f"`{default_db}`.*" in docs
    assert "MYSQL_ROOT_HOST: localhost" in docs


def test_main_returns_nonzero_with_clear_error_when_docker_unavailable(
    migration, monkeypatch, capsys
):
    monkeypatch.setattr(
        migration.sys,
        "argv",
        ["migrate_compose_mysql_account.py", "--apply"],
    )
    monkeypatch.setattr(migration.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(migration.getpass, "getpass", lambda _prompt="": "old-root")
    monkeypatch.setattr(
        migration.subprocess,
        "run",
        Mock(side_effect=FileNotFoundError("docker")),
    )
    exit_code = migration.main()
    captured = capsys.readouterr()
    assert exit_code == 1
    assert "Docker Compose 不可用或超时" in captured.err
