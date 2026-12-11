"""Dynamische Sozialversicherungswerte & Krankenkassen-Zusatzbeiträge (automatischer Abruf ohne Code-Update).

Revision ID: 0050
Revises: 0049
"""

from alembic import op

revision = "0050"
down_revision = "0049"
branch_labels = None
depends_on = None

STATEMENTS: list[str] = [
    """
    CREATE TABLE IF NOT EXISTS sv_parameters (
        year                      INTEGER PRIMARY KEY,
        bbg_rv_month              NUMERIC(10, 2) NOT NULL,
        bbg_kv_month              NUMERIC(10, 2) NOT NULL,
        rv_rate                   NUMERIC(6, 3)  NOT NULL,
        av_rate                   NUMERIC(6, 3)  NOT NULL,
        kv_rate                   NUMERIC(6, 3)  NOT NULL,
        kv_additional_rate        NUMERIC(6, 3)  NOT NULL,
        pv_rate                   NUMERIC(6, 3)  NOT NULL,
        pv_childless_surcharge    NUMERIC(6, 3)  NOT NULL DEFAULT 0.600,
        pv_child_reduction        NUMERIC(6, 3)  NOT NULL DEFAULT 0.250,
        pv_saxony_extra_employee  NUMERIC(6, 3)  NOT NULL DEFAULT 0.500,
        u1_rate                   NUMERIC(6, 3)  NOT NULL DEFAULT 1.500,
        u2_rate                   NUMERIC(6, 3)  NOT NULL DEFAULT 0.440,
        insolvency_levy           NUMERIC(6, 3)  NOT NULL DEFAULT 0.150,
        minijob_limit             NUMERIC(10, 2) NOT NULL,
        midijob_upper             NUMERIC(10, 2) NOT NULL DEFAULT 2000.00,
        midijob_factor            NUMERIC(8, 6)  NOT NULL,
        minimum_wage              NUMERIC(8, 2)  NOT NULL,
        basic_allowance           NUMERIC(10, 2) NOT NULL,
        solz_threshold_single     NUMERIC(10, 2) NOT NULL DEFAULT 20350.00,
        source                    VARCHAR(80)    NOT NULL DEFAULT 'builtin',
        source_url                TEXT,
        source_sha256             VARCHAR(64),
        fetched_at                TIMESTAMPTZ,
        verified                  BOOLEAN        NOT NULL DEFAULT true,
        updated_by                VARCHAR(200)   NOT NULL DEFAULT 'system',
        updated_at                TIMESTAMPTZ    NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS health_insurer_rates (
        betriebsnummer     VARCHAR(16) PRIMARY KEY,
        name               VARCHAR(200) NOT NULL,
        kv_additional_rate NUMERIC(6, 3) NOT NULL,
        u1_rate            NUMERIC(6, 3),
        u2_rate            NUMERIC(6, 3),
        valid_from         DATE NOT NULL DEFAULT CURRENT_DATE,
        source             VARCHAR(80) NOT NULL DEFAULT 'itsg',
        updated_at         TIMESTAMPTZ NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS ix_health_insurer_name ON health_insurer_rates (name)",
]


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    raise RuntimeError("Rückwärts-Migration ist im GoBD-System nicht vorgesehen")
