"""Regression for the legacy MySQL DATE migration (#166)."""

import importlib.util
from io import StringIO
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

from alembic.migration import MigrationContext
from alembic.operations import Operations

pytestmark = pytest.mark.unit


@pytest.fixture
def migration():
    path = Path(__file__).resolve().parents[1] / "alembic/versions/20261129_user_datetime.py"
    spec = importlib.util.spec_from_file_location("user_datetime_migration", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_mysql_date_altered_and_datetime_unchanged(migration, monkeypatch):
    conn = MagicMock()
    conn.dialect.name = "mysql"
    inspector = MagicMock()
    inspector.has_table.return_value = True
    monkeypatch.setattr(migration.op, "get_bind", lambda: conn)
    monkeypatch.setattr(migration.sa, "inspect", lambda _: inspector)
    output = StringIO()
    context = MigrationContext.configure(
        dialect=mysql.dialect(), opts={"as_sql": True, "output_buffer": output}
    )
    monkeypatch.setattr(migration.op, "alter_column", Operations(context).alter_column)
    column = {"name": "create_time", "type": mysql.DATE(), "nullable": True, "default": None}
    inspector.get_columns.return_value = [column]
    migration.upgrade()
    ddl = output.getvalue()
    assert "DATETIME NULL" in ddl
    assert "NOT NULL" not in ddl
    column["type"] = mysql.DATETIME()
    migration.upgrade()
    assert output.getvalue() == ddl


def test_missing_or_unexpected_column_fails_closed(migration, monkeypatch):
    inspector = MagicMock()
    inspector.has_table.return_value = True
    monkeypatch.setattr(migration.op, "get_bind", MagicMock())
    monkeypatch.setattr(migration.sa, "inspect", lambda _: inspector)
    alter = MagicMock()
    monkeypatch.setattr(migration.op, "alter_column", alter)
    inspector.get_columns.return_value = []
    with pytest.raises(RuntimeError, match="missing"):
        migration.upgrade()
    inspector.get_columns.return_value = [{"name": "create_time", "type": sa.Integer()}]
    with pytest.raises(RuntimeError, match="unexpected"):
        migration.upgrade()
    alter.assert_not_called()


def test_no_lossy_downgrade(migration):
    with pytest.raises(RuntimeError, match="lose time precision"):
        migration.downgrade()
