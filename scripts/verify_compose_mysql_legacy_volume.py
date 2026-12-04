"""Exercise the #163 migration in disposable, isolated MySQL 8 Compose volumes."""

from __future__ import annotations

import json
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml
from migrate_compose_mysql_account import MigrationError, migrate, mysql, target_config

ROOT = Path(__file__).resolve().parents[1]
TABLE_SQL = "CREATE TABLE verify_legacy (id INT PRIMARY KEY); INSERT INTO verify_legacy VALUES (163);"
READ_SQL = "SELECT id FROM verify_legacy;"
APP_ARGS = ["--protocol=TCP", "-h", "127.0.0.1", "-N", "-B"]


def compose_checked(command: list[str], *, phase: str, timeout: int = 220) -> None:
    try:
        completed = subprocess.run(
            command, capture_output=True, text=True, timeout=timeout, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        raise MigrationError(f"{phase}失败：Docker Compose 不可调用或超时。") from None
    if completed.returncode != 0:
        raise MigrationError(f"{phase}失败，Compose 退出码 {completed.returncode}。")


def write_fixture(
    path: Path,
    target: dict,
    *,
    root: str,
    username: str,
    database: str,
    password: str | None,
) -> None:
    service: dict = {
        "image": target["image"],
        "environment": {
            "MYSQL_ROOT_PASSWORD": root,
            "MYSQL_ROOT_HOST": "localhost",
            "MYSQL_DATABASE": database,
        },
        "volumes": ["mysql_data:/var/lib/mysql"],
        "healthcheck": {
            "test": [
                "CMD-SHELL",
                "mysqladmin --protocol=TCP -h 127.0.0.1 ping --silent",
            ],
            "interval": "3s",
            "timeout": "5s",
            "retries": 10,
            "start_period": "20s",
        },
    }
    if password is not None:
        service["environment"].update(MYSQL_USER=username, MYSQL_PASSWORD=password)
        service["healthcheck"]["test"] = target["healthcheck"]["test"]
        service["entrypoint"] = target["entrypoint"]
        service["command"] = target["command"]
    # No public port, reused project name, or non-test volume is read from the environment.
    payload = {
        "services": {"mysql": service},
        "volumes": {"mysql_data": {}},
        "networks": {"default": {"internal": True}},
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    path.chmod(0o600)


def expect_failure(action, *, reason: str) -> None:
    try:
        action()
    except MigrationError:
        return
    raise MigrationError(f"{reason}：本应失败，测试停止。")


def verify() -> None:
    compose_checked(
        ["docker", "compose", "version"], phase="检查隔离测试所需的 Docker Compose"
    )
    source = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    target = source["services"]["mysql"]
    project = "wb163" + secrets.token_hex(6)
    root = secrets.token_hex(24)
    initial_password = secrets.token_hex(24)
    rotated_password = secrets.token_hex(24)
    database = "wb"
    username = "weibo"
    root_args = ["--protocol=socket", "-uroot", "-D", database, "-N", "-B"]
    app_args = [*APP_ARGS, "-u", username, "-D", database]

    with tempfile.TemporaryDirectory(prefix="weibo-volume-verification-") as folder:
        path = Path(folder)
        config = path / "compose.json"
        write_fixture(
            config,
            target,
            root=root,
            username=username,
            database=database,
            password=None,
        )
        command = [
            "docker",
            "compose",
            "--project-directory",
            folder,
            "-p",
            project,
            "-f",
            str(config),
        ]
        try:
            compose_checked(
                [*command, "up", "-d", "--wait", "--wait-timeout", "120"],
                phase="启动隔离旧数据卷",
            )
            mysql(command, root, TABLE_SQL, root_args, "写入隔离旧卷样本")
            expect_failure(
                lambda: mysql(
                    command, initial_password, READ_SQL, app_args, "检测迁移前应用账号"
                ),
                reason="旧卷不应已有目标账号",
            )

            write_fixture(
                config,
                target,
                root=root,
                username=username,
                database=database,
                password=initial_password,
            )
            if target_config(command) != (username, database, initial_password):
                raise MigrationError("迁移前目标 Compose 的应用配置不一致。")
            migrate(command, root)
            migrate(command, root)
            if (
                mysql(
                    command,
                    initial_password,
                    READ_SQL,
                    app_args,
                    "重复迁移后读取旧数据",
                )
                != "163"
            ):
                raise MigrationError("重复迁移后未取回原数据样本。")

            write_fixture(
                config,
                target,
                root=root,
                username=username,
                database=database,
                password=rotated_password,
            )
            migrate(command, root)
            expect_failure(
                lambda: mysql(
                    command, initial_password, READ_SQL, app_args, "检测隔离旧应用密码"
                ),
                reason="迁移后旧密码不应再登录",
            )
            compose_checked(
                [*command, "up", "-d", "--wait", "--wait-timeout", "120"],
                phase="安全配置重启同一测试卷",
            )
            grants = mysql(
                command,
                root,
                f"SHOW GRANTS FOR '{username}'@'%';",
                root_args,
                "检查应用授权范围",
            )
            if f"`{database}`.*" not in grants or "WITH GRANT OPTION" in grants:
                raise MigrationError("回读的应用授权范围不符。")
            if (
                mysql(command, rotated_password, READ_SQL, app_args, "重启后读取原数据")
                != "163"
            ):
                raise MigrationError("重启后未保留原数据。")
            print(
                "Legacy MySQL volume: absent-account check, provision, idempotent rerun, rotation, health and data retention passed."
            )
        except BaseException:
            try:
                compose_checked(
                    [*command, "down", "--volumes", "--remove-orphans"],
                    phase="清理隔离测试项目",
                    timeout=100,
                )
            except MigrationError as cleanup_error:
                print(str(cleanup_error), file=sys.stderr)
            raise
        else:
            compose_checked(
                [*command, "down", "--volumes", "--remove-orphans"],
                phase="清理隔离测试项目",
                timeout=100,
            )


if __name__ == "__main__":
    try:
        verify()
    except MigrationError as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
