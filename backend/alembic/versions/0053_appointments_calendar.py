"""Terminkalender mit Kunden-, Dienstleistungs- und Produktzuordnung sowie direkter Rechnungsstellung.

Revision ID: 0053
Revises: 0052
"""

from alembic import op

revision = "0053"
down_revision = "0052"
branch_labels = None
depends_on = None

STATEMENTS: list[str] = [
    """
    CREATE TABLE appointments (
        id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id     UUID NOT NULL,
        title         TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 200),
        customer_id   UUID REFERENCES customers (id),
        branch_id     UUID REFERENCES branches (id) ON DELETE SET NULL,
        assignee_name TEXT CHECK (assignee_name IS NULL OR length(assignee_name) <= 120),
        location      TEXT CHECK (location IS NULL OR length(location) <= 200),
        starts_at     TIMESTAMPTZ NOT NULL,
        ends_at       TIMESTAMPTZ NOT NULL,
        status        TEXT NOT NULL DEFAULT 'scheduled'
                      CHECK (status IN ('scheduled', 'confirmed', 'completed', 'cancelled')),
        color         TEXT NOT NULL DEFAULT '#2563eb' CHECK (color ~ '^#[0-9a-fA-F]{6}$'),
        notes         TEXT CHECK (notes IS NULL OR length(notes) <= 4000),
        invoice_id    UUID REFERENCES invoices (id) ON DELETE SET NULL,
        created_by    TEXT NOT NULL,
        created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
        CHECK (ends_at > starts_at)
    )
    """,
    "CREATE INDEX ix_appointments_tenant_range ON appointments (tenant_id, starts_at, ends_at)",
    "CREATE INDEX ix_appointments_customer ON appointments (tenant_id, customer_id)",
    "CREATE INDEX ix_appointments_branch ON appointments (tenant_id, branch_id)",
    """
    CREATE TABLE appointment_items (
        id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        appointment_id UUID NOT NULL REFERENCES appointments (id) ON DELETE CASCADE,
        position       INT NOT NULL CHECK (position BETWEEN 1 AND 200),
        product_id     UUID REFERENCES products (id),
        description    TEXT NOT NULL CHECK (length(description) BETWEEN 1 AND 1000),
        quantity       NUMERIC(19,4) NOT NULL CHECK (quantity > 0),
        unit_code      TEXT NOT NULL CHECK (unit_code IN ('C62','HUR','MIN','DAY','WEE','MON','ANN','LS','KMT')),
        unit_price     NUMERIC(19,4) NOT NULL CHECK (unit_price >= 0),
        tax_case       TEXT NOT NULL,
        UNIQUE (appointment_id, position)
    )
    """,
    "CREATE INDEX ix_appointment_items_appt ON appointment_items (appointment_id)",
]


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    raise RuntimeError("Rückwärts-Migration ist im GoBD-System nicht vorgesehen")
