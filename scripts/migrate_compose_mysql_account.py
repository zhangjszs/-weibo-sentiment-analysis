"""Explicitly provision the dedicated application account in an existing MySQL volume."""

import argparse
import getpass
import json
import re
import subprocess
import sys


class MigrationError(RuntimeError):
    """Safe error message; never include subprocess output or passwords."""


def run_checked(command, *, stage, payload=None):
    try:
        result = subprocess.run(
            command, input=payload, text=True, capture_output=True, timeout=60, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        raise MigrationError(f"{stage}失败：Docker Compose 不可用或超时。") from None
    if result.returncode:
        raise MigrationError(f"{stage}失败（退出码 {result.returncode}）；检查现有实例及凭据。")
    return result.stdout.strip()


def target_config(compose):
    try:
        env = json.loads(run_checked([*compose, "config", "--format", "json"], stage="配置解析"))[
            "services"
        ]["mysql"]["environment"]
        user, database, password = (env[k] for k in ("MYSQL_USER", "MYSQL_DATABASE", "MYSQL_PASSWORD"))
    except (KeyError, TypeError, ValueError):
        raise MigrationError("目标 Compose 必须定义 MYSQL_USER、MYSQL_DATABASE、MYSQL_PASSWORD。") from None
    if not isinstance(user, str) or not re.fullmatch(r"[A-Za-z0-9_]{1,32}", user) or user.lower() == "root":
        raise MigrationError("应用账号必须为专用非 root 名称（字母、数字、下划线）。")
    # MySQL database-level GRANT can interpret '_' and '%' as wildcards.
    # Limit this helper to unambiguous database names instead of guessing SQL mode.
    if (
        not isinstance(database, str)
        or not re.fullmatch(r"[A-Za-z0-9]{1,64}", database)
        or database.lower() in {"mysql", "sys", "information_schema", "performance_schema"}
    ):
        raise MigrationError("业务库名必须仅含字母和数字，且不能是系统库；其他名称需人工迁移。")
    if not isinstance(password, str) or not re.fullmatch(r"[0-9a-fA-F]{32,}", password):
        raise MigrationError("MYSQL_PASSWORD 必须为至少 32 位随机十六进制字符串。")
    if password == env.get("MYSQL_ROOT_PASSWORD"):
        raise MigrationError("应用密码不得与目标 root 密码相同。")
    return user, database, password


def account_sql(user, database, password):
    # 纵深防御：即便绕过 target_config 直调本函数，注入形态的标识符/口令
    # 也必须先被拒——校验规则与 target_config 保持一致（#163 后续）
    if not isinstance(user, str) or not re.fullmatch(r"[A-Za-z0-9_]{1,32}", user) or user.lower() == "root":
        raise MigrationError("应用账号必须为专用非 root 名称（字母、数字、下划线）。")
    if (
        not isinstance(database, str)
        or not re.fullmatch(r"[A-Za-z0-9]{1,64}", database)
        or database.lower() in {"mysql", "sys", "information_schema", "performance_schema"}
    ):
        raise MigrationError("业务库名必须仅含字母和数字，且不能是系统库；其他名称需人工迁移。")
    if not isinstance(password, str) or not re.fullmatch(r"[0-9a-fA-F]{32,}", password):
        raise MigrationError("MYSQL_PASSWORD 必须为至少 32 位随机十六进制字符串。")
    account = f"'{user}'@'%'"
    return (
        f"CREATE USER IF NOT EXISTS {account} IDENTIFIED BY '{password}';\n"
        f"ALTER USER {account} IDENTIFIED BY '{password}';\n"
        f"GRANT ALL PRIVILEGES ON `{database}`.* TO {account};\n"
    )


# The password is passed on stdin, not in argv or a generated file. Never log
# payloads, Compose's resolved configuration or raw mysql output on failure.
_CLIENT = 'IFS= read -r MYSQL_PWD; export MYSQL_PWD; exec mysql "$@"'


def mysql(compose, password, sql, args, stage):
    return run_checked(
        [*compose, "exec", "-T", "mysql", "sh", "-ec", _CLIENT, "mysql-client", *args],
        stage=stage,
        payload=f"{password}\n{sql}\n",
    )


def migrate(compose, root_password):
    user, database, password = target_config(compose)
    if not root_password or "\n" in root_password or "\r" in root_password:
        raise MigrationError("当前 root 密码必须为非空单行。")
    if password == root_password:
        raise MigrationError("应用密码不得与当前 root 密码相同。")
    root_args = ["--protocol=socket", "-uroot", "--batch", "--skip-column-names"]

    def root(sql, stage):
        return mysql(compose, root_password, sql, root_args, stage)

    found = root(
        f"SELECT SCHEMA_NAME FROM information_schema.schemata WHERE SCHEMA_NAME = '{database}';",
        "现有业务库检查",
    )
    if found != database:
        raise MigrationError("目标业务库不存在或名称不完全匹配；不会创建新库。")
    hosts = root(f"SELECT Host FROM mysql.user WHERE User = '{user}';", "应用账号检查")
    if hosts and hosts != "%":
        raise MigrationError("发现同名非 % Host 账号；请先核验账号归属和连接匹配规则。")
    if hosts:
        grants = root(f"SHOW GRANTS FOR '{user}'@'%';", "既有授权检查")
        for grant in grants.splitlines():
            privileges, sep, rest = grant.partition(" ON ")
            scope, to, _ = rest.partition(" TO ")
            if not sep or not to or "WITH GRANT OPTION" in grant.upper() or not (
                (privileges == "GRANT USAGE" and scope == "*.*")
                or (privileges.startswith("GRANT ") and scope == f"`{database}`.*")
            ):
                raise MigrationError("既有账号含其他库、全局权限或角色；请先人工审计。")
        if not grants:
            raise MigrationError("无法确认既有账号权限；停止迁移。")
    root(account_sql(user, database, password), "应用账号创建及授权")
    verified = mysql(
        compose, password, "SELECT 1;",
        ["--protocol=TCP", "-h", "127.0.0.1", "-u", user, "-D", database, "-N", "-B"],
        "应用账号 TCP 登录验证",
    )
    if verified != "1":
        raise MigrationError("应用账号验证未返回预期结果；不要启动业务服务。")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", default=".env", help="目标部署配置文件")
    parser.add_argument("--apply", action="store_true", help="确认已备份并获准修改现有账号")
    args = parser.parse_args()
    if not args.apply or not sys.stdin.isatty():
        parser.error("必须在交互式终端确认备份后显式传入 --apply。")
    try:
        migrate(["docker", "compose", "--env-file", args.env_file], getpass.getpass("当前 MySQL root 密码: "))
    except MigrationError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print("应用账号已就绪，TCP 登录验证成功。未修改 root、数据库结构或启动服务。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
