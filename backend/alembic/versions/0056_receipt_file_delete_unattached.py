"""Löschen von Belegdateien, die nie einem Beleg zugeordnet wurden (Fehl-Uploads aus dem Belegpostfach/UI).

Zugewiesene Dateien bleiben unveränderlich (GoBD): UPDATE bleibt verboten, DELETE nur für
Dateien ohne Referenz aus receipts.file_id und receipt_extractions.file_id (per Trigger erzwungen).

Revision ID: 0056
Revises: 0055
"""

from alembic import op

revision = "0056"
down_revision = "0055"
branch_labels = None
depends_on = None

STATEMENTS: list[str] = [
    """
    CREATE FUNCTION receipt_file_delete_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        IF EXISTS (SELECT 1 FROM receipts r WHERE r.file_id = OLD.id)
           OR EXISTS (SELECT 1 FROM receipt_extractions e WHERE e.file_id = OLD.id) THEN
            RAISE EXCEPTION 'receipt_files: DELETE verboten – Datei ist einem Beleg zugeordnet'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        RETURN OLD;
    END;
    $$
    """,
    "DROP TRIGGER receipt_files_immutable ON receipt_files",
    "CREATE TRIGGER receipt_files_immutable BEFORE UPDATE ON receipt_files "
    "FOR EACH ROW EXECUTE FUNCTION forbid_modification()",
    "CREATE TRIGGER receipt_files_delete_guard BEFORE DELETE ON receipt_files "
    "FOR EACH ROW EXECUTE FUNCTION receipt_file_delete_guard()",
    "GRANT DELETE ON receipt_files TO openemployed_app",
]


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    raise RuntimeError("Rückwärts-Migration ist im GoBD-System nicht vorgesehen")