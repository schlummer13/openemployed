"""Open Banking (PSD2: Enable Banking, GoCardless, Wise) für Banken ohne FinTS (z. B. N26) + DB-gestützter FinTS-TAN-Dialog.

Revision ID: 0049
Revises: 0048
"""

from alembic import op

revision = "0049"
down_revision = "0048"
branch_labels = None
depends_on = None

STATEMENTS: list[str] = [
    "ALTER TABLE bank_transactions DROP CONSTRAINT IF EXISTS bank_transactions_source_check",
    "ALTER TABLE bank_transactions ADD CONSTRAINT bank_transactions_source_check "
    "CHECK (source IN ('csv', 'file', 'fints', 'enable_banking', 'gocardless', 'wise'))",
    "ALTER TABLE bank_balances DROP CONSTRAINT IF EXISTS bank_balances_source_check",
    "ALTER TABLE bank_balances ADD CONSTRAINT bank_balances_source_check "
    "CHECK (source IN ('manual', 'camt', 'fints', 'enable_banking', 'gocardless', 'wise'))",
    "ALTER TABLE bank_connections DROP CONSTRAINT IF EXISTS bank_connections_kind_check",
    "ALTER TABLE bank_connections ADD CONSTRAINT bank_connections_kind_check "
    "CHECK (kind IN ('fints', 'file', 'enable_banking', 'gocardless', 'wise'))",
    "ALTER TABLE bank_connections ADD COLUMN IF NOT EXISTS provider VARCHAR(32) NOT NULL DEFAULT 'fints'",
    "ALTER TABLE bank_connections ADD COLUMN IF NOT EXISTS aspsp_name VARCHAR(150)",
    "ALTER TABLE bank_connections ADD COLUMN IF NOT EXISTS aspsp_country VARCHAR(4) DEFAULT 'DE'",
    "ALTER TABLE bank_connections ADD COLUMN IF NOT EXISTS external_account_id VARCHAR(200)",
    "ALTER TABLE bank_connections ADD COLUMN IF NOT EXISTS session_id VARCHAR(200)",
    "ALTER TABLE bank_connections ADD COLUMN IF NOT EXISTS consent_valid_until TIMESTAMPTZ",
    "ALTER TABLE bank_connections ADD COLUMN IF NOT EXISTS credentials_enc TEXT",
    "ALTER TABLE bank_connections ADD COLUMN IF NOT EXISTS psu_type VARCHAR(20) DEFAULT 'business'",
    """
    CREATE TABLE IF NOT EXISTS open_banking_states (
        state           VARCHAR(120) PRIMARY KEY,
        tenant_id       UUID NOT NULL,
        user_id         UUID NOT NULL,
        provider        VARCHAR(32) NOT NULL,
        aspsp_name      VARCHAR(150) NOT NULL,
        aspsp_country   VARCHAR(4) NOT NULL DEFAULT 'DE',
        psu_type        VARCHAR(20) NOT NULL DEFAULT 'business',
        requisition_id  VARCHAR(200),
        created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
        expires_at      TIMESTAMPTZ NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_ob_states_exp ON open_banking_states (expires_at)",
    """
    CREATE TABLE IF NOT EXISTS fints_pending_dialogs (
        token           VARCHAR(120) PRIMARY KEY,
        tenant_id       UUID NOT NULL,
        user_id         UUID NOT NULL,
        connection_id   UUID NOT NULL,
        payload_enc     TEXT NOT NULL,
        created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
        expires_at      TIMESTAMPTZ NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_fints_pending_exp ON fints_pending_dialogs (expires_at)",
]


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    raise RuntimeError("Rückwärts-Migration ist im GoBD-System nicht vorgesehen")
