"""Align the legacy user.create_time DATE column with the ORM DateTime.

Revision ID: 20261129c166
Revises: f6a7b8c9d0e1
"""

import sqlalchemy as sa

from alembic import op

revision = "20261129c166"
down_revision = "f6a7b8c9d0e1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    if not inspector.has_table("user"):
        return
    column = next(
        (c for c in inspector.get_columns("user") if c["name"] == "create_time"),
        None,
    )
    if column is None:
        raise RuntimeError("user.create_time is missing; inspect schema before migration")
    if isinstance(column["type"], sa.DateTime):
        return
    if not isinstance(column["type"], sa.Date):
        raise RuntimeError("unexpected user.create_time type; inspect schema before migration")
    if conn.dialect.name == "sqlite":
        # SQLite stores legacy ISO dates as text. CAST(... AS DATETIME) would
        # turn them into years, so preserve the values during table recreation.
        raise RuntimeError("legacy SQLite DATE requires a separate data-preserving migration")
    if conn.dialect.name != "mysql":
        raise RuntimeError("unsupported database dialect for legacy DATE migration")
    op.alter_column(
        "user",
        "create_time",
        type_=sa.DateTime(),
        existing_type=column["type"],
        existing_nullable=column["nullable"],
        existing_server_default=column["default"],
    )


def downgrade() -> None:
    # Narrowing DATETIME to DATE would irreversibly discard stored times.
    raise RuntimeError("downgrade would lose time precision; restore a verified backup instead")
