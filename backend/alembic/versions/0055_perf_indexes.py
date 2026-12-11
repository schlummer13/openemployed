"""Performance-Indizes für Journal-Abgleiche (ensure_postings), Standort-BWA und Zahlungsabfragen.

Revision ID: 0055
Revises: 0054
"""

from alembic import op

revision = "0055"
down_revision = "0054"
branch_labels = None
depends_on = None

STATEMENTS: list[str] = [
    "CREATE INDEX IF NOT EXISTS ix_journal_entries_source ON journal_entries (source_type, source_id)",
    "CREATE INDEX IF NOT EXISTS ix_journal_entries_tenant_branch_date ON journal_entries (tenant_id, branch_id, entry_date)",
    "CREATE INDEX IF NOT EXISTS ix_payments_tenant_paid_on ON payments (tenant_id, paid_on) WHERE reversed_at IS NULL",
    "CREATE INDEX IF NOT EXISTS ix_receipts_tenant_paid_on ON receipts (tenant_id, paid_on) WHERE status = 'booked'",
]


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    raise RuntimeError("Rückwärts-Migration ist im GoBD-System nicht vorgesehen")
