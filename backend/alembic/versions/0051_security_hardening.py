"""Sicherheitshärtung: TOTP-Replay-Schutz (totp_last_step) und fehlende GoBD-REVOKEs/Trigger auf neueren Tabellen.

Revision ID: 0051
Revises: 0050
"""

from alembic import op

revision = "0051"
down_revision = "0050"
branch_labels = None
depends_on = None

STATEMENTS: list[str] = [
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS totp_last_step BIGINT",
    """
    CREATE OR REPLACE FUNCTION forbid_month_closing_change() RETURNS TRIGGER AS $$
    BEGIN
        RAISE EXCEPTION 'Monatsabschlüsse sind unveränderlich (GoBD)' USING ERRCODE = '42501';
    END;
    $$ LANGUAGE plpgsql
    """,
    """
    DO $$
    BEGIN
        IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'trg_month_closings_immutable') THEN
            CREATE TRIGGER trg_month_closings_immutable
                BEFORE UPDATE OR DELETE OR TRUNCATE ON month_closings
                FOR EACH STATEMENT EXECUTE FUNCTION forbid_month_closing_change();
        END IF;
    END $$
    """,
    """
    DO $$
    BEGIN
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'openemployed_app') THEN
            REVOKE DELETE, TRUNCATE ON archive_documents, payslips, closing_entries, asset_depreciations, month_closings FROM openemployed_app;
            REVOKE UPDATE ON closing_entries, asset_depreciations, month_closings FROM openemployed_app;
        END IF;
    END $$
    """,
]


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    raise RuntimeError("Rückwärts-Migration ist im GoBD-System nicht vorgesehen")
