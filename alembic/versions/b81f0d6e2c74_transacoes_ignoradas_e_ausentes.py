"""Transações ignoradas pelo usuário e ausentes na Pluggy.

Revision ID: b81f0d6e2c74
Revises: e1b7d3a96c25
"""

import sqlalchemy as sa
from alembic import op

revision = "b81f0d6e2c74"
down_revision = "e1b7d3a96c25"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("transacao") as table:
        table.add_column(
            sa.Column("ignorada_usuario", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        table.add_column(
            sa.Column("ausente_na_pluggy", sa.Boolean(), nullable=False, server_default=sa.false())
        )


def downgrade() -> None:
    with op.batch_alter_table("transacao") as table:
        table.drop_column("ausente_na_pluggy")
        table.drop_column("ignorada_usuario")
