"""Niederlassungen (Betriebsstätten) unter einer Firma für getrennte Auswertung und Analyse.

Revision ID: 0048
Revises: 0047
"""

from alembic import op

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None

STATEMENTS: list[str] = [
    """
    CREATE TABLE branches (
        id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id       UUID NOT NULL,
        code            VARCHAR(20) NOT NULL,
        name            VARCHAR(150) NOT NULL,
        street          VARCHAR(200),
        postal_code     VARCHAR(16),
        city            VARCHAR(120),
        state           VARCHAR(4),
        color           VARCHAR(20) NOT NULL DEFAULT '#0d9488',
        is_headquarters BOOLEAN NOT NULL DEFAULT false,
        notes           TEXT,
        archived_at     TIMESTAMPTZ,
        created_by      VARCHAR(200) NOT NULL,
        created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
        UNIQUE (tenant_id, code)
    )
    """,
    "CREATE INDEX ix_branches_tenant ON branches (tenant_id, archived_at, name)",
    "ALTER TABLE invoices ADD COLUMN IF NOT EXISTS branch_id UUID REFERENCES branches(id) ON DELETE SET NULL",
    "CREATE INDEX IF NOT EXISTS ix_invoices_branch ON invoices (tenant_id, branch_id)",
    "ALTER TABLE offers ADD COLUMN IF NOT EXISTS branch_id UUID REFERENCES branches(id) ON DELETE SET NULL",
    "CREATE INDEX IF NOT EXISTS ix_offers_branch ON offers (tenant_id, branch_id)",
    "ALTER TABLE contracts ADD COLUMN IF NOT EXISTS branch_id UUID REFERENCES branches(id) ON DELETE SET NULL",
    "CREATE INDEX IF NOT EXISTS ix_contracts_branch ON contracts (tenant_id, branch_id)",
    "ALTER TABLE receipts ADD COLUMN IF NOT EXISTS branch_id UUID REFERENCES branches(id) ON DELETE SET NULL",
    "CREATE INDEX IF NOT EXISTS ix_receipts_branch ON receipts (tenant_id, branch_id)",
    "ALTER TABLE journal_entries ADD COLUMN IF NOT EXISTS branch_id UUID REFERENCES branches(id) ON DELETE SET NULL",
    "CREATE INDEX IF NOT EXISTS ix_journal_entries_branch ON journal_entries (tenant_id, branch_id)",
    "ALTER TABLE employees ADD COLUMN IF NOT EXISTS branch_id UUID REFERENCES branches(id) ON DELETE SET NULL",
    "CREATE INDEX IF NOT EXISTS ix_employees_branch ON employees (tenant_id, branch_id)",
    "ALTER TABLE projects ADD COLUMN IF NOT EXISTS branch_id UUID REFERENCES branches(id) ON DELETE SET NULL",
    "CREATE INDEX IF NOT EXISTS ix_projects_branch ON projects (tenant_id, branch_id)",
    "ALTER TABLE budget_areas ADD COLUMN IF NOT EXISTS branch_id UUID REFERENCES branches(id) ON DELETE SET NULL",
    "CREATE INDEX IF NOT EXISTS ix_budget_areas_branch ON budget_areas (tenant_id, branch_id)",
    "ALTER TABLE leads ADD COLUMN IF NOT EXISTS branch_id UUID REFERENCES branches(id) ON DELETE SET NULL",
    "CREATE INDEX IF NOT EXISTS ix_leads_branch ON leads (tenant_id, branch_id)",
]


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    raise RuntimeError("Rückwärts-Migration ist im GoBD-System nicht vorgesehen")
