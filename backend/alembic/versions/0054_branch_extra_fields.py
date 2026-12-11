"""Zusatzfelder für Niederlassungen (country_code, manager_name, email, phone, cost_center).

Revision ID: 0054
Revises: 0053
"""

from alembic import op

revision = "0054"
down_revision = "0053"
branch_labels = None
depends_on = None

STATEMENTS: list[str] = [
    "ALTER TABLE branches ADD COLUMN IF NOT EXISTS country_code VARCHAR(4) NOT NULL DEFAULT 'DE'",
    "ALTER TABLE branches ADD COLUMN IF NOT EXISTS manager_name VARCHAR(150)",
    "ALTER TABLE branches ADD COLUMN IF NOT EXISTS email VARCHAR(200)",
    "ALTER TABLE branches ADD COLUMN IF NOT EXISTS phone VARCHAR(50)",
    "ALTER TABLE branches ADD COLUMN IF NOT EXISTS cost_center VARCHAR(32)",
]


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    raise RuntimeError("Rückwärts-Migration ist im GoBD-System nicht vorgesehen")
