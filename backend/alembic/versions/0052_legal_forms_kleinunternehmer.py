"""Rechtsformen (Einzelunternehmen, Freiberufler, GbR, UG, GmbH) und Kleinunternehmerregelung (§ 19 UStG).

Revision ID: 0052
Revises: 0051

Erweitert ``company_profiles`` um alle gängigen deutschen Rechtsformen, die Kleinunternehmerregelung
(§ 19 UStG), Gewinnermittlungsart (Bilanz / EÜR) und Ist-Versteuerung (§ 20 UStG). Ergänzt außerdem
``products.tax_case`` (OUT_KLEINUNTERNEHMER + Auslandsfälle), ``tax_prepayments.tax`` (est) sowie
die DATEV-Standardkonten für Kleinunternehmer und Privatkonten (SKR03/SKR04).
"""

from alembic import op

revision = "0052"
down_revision = "0051"
branch_labels = None
depends_on = None

STATEMENTS: list[str] = [
    # 1. company_profiles: neue Spalten für Kleinunternehmer, Gewinnermittlung, Ist-Versteuerung
    "ALTER TABLE company_profiles ADD COLUMN IF NOT EXISTS small_business BOOLEAN NOT NULL DEFAULT false",
    "ALTER TABLE company_profiles ADD COLUMN IF NOT EXISTS accounting_method TEXT NOT NULL DEFAULT 'bilanz' "
    "CHECK (accounting_method IN ('bilanz', 'euer'))",
    "ALTER TABLE company_profiles ADD COLUMN IF NOT EXISTS vat_cash_accounting BOOLEAN NOT NULL DEFAULT false",
    # 2. Bestehende CHECK-Constraints auf company_profiles dynamisch ersetzen
    """
    DO $$
    DECLARE r RECORD;
    BEGIN
        FOR r IN
            SELECT conname
            FROM pg_constraint
            WHERE conrelid = 'company_profiles'::regclass
              AND contype = 'c'
              AND (
                  pg_get_constraintdef(oid) LIKE '%legal_form%'
                  OR pg_get_constraintdef(oid) LIKE '%position(%'
              )
        LOOP
            EXECUTE format('ALTER TABLE company_profiles DROP CONSTRAINT %I', r.conname);
        END LOOP;
    END $$;
    """,
    """
    ALTER TABLE company_profiles
        ADD CONSTRAINT company_profiles_legal_form_check
        CHECK (legal_form IN ('UG (haftungsbeschränkt)', 'GmbH', 'Einzelunternehmen', 'Freiberufler', 'GbR'))
    """,
    """
    ALTER TABLE company_profiles
        ADD CONSTRAINT company_profiles_corp_name_check
        CHECK (
            legal_form NOT IN ('UG (haftungsbeschränkt)', 'GmbH')
            OR position(legal_form IN legal_name) > 0
        )
    """,
    # 3. products.tax_case erweitern (OUT_KLEINUNTERNEHMER + EU/Drittland)
    """
    DO $$
    DECLARE r RECORD;
    BEGIN
        FOR r IN
            SELECT conname
            FROM pg_constraint
            WHERE conrelid = 'products'::regclass
              AND contype = 'c'
              AND pg_get_constraintdef(oid) LIKE '%tax_case%'
        LOOP
            EXECUTE format('ALTER TABLE products DROP CONSTRAINT %I', r.conname);
        END LOOP;
    END $$;
    """,
    """
    ALTER TABLE products
        ADD CONSTRAINT products_tax_case_check
        CHECK (tax_case IN (
            'OUT_DE_19', 'OUT_DE_7', 'OUT_KLEINUNTERNEHMER',
            'OUT_EU_B2B_SERVICE', 'OUT_EU_B2B_GOODS', 'OUT_DRITTLAND_SERVICE'
        ))
    """,
    # 4. tax_prepayments.tax um 'est' (Einkommensteuer-Vorauszahlung) erweitern
    """
    DO $$
    DECLARE r RECORD;
    BEGIN
        FOR r IN
            SELECT conname
            FROM pg_constraint
            WHERE conrelid = 'tax_prepayments'::regclass
              AND contype = 'c'
              AND pg_get_constraintdef(oid) LIKE '%ust_svz%'
        LOOP
            EXECUTE format('ALTER TABLE tax_prepayments DROP CONSTRAINT %I', r.conname);
        END LOOP;
    END $$;
    """,
    """
    ALTER TABLE tax_prepayments
        ADD CONSTRAINT tax_prepayments_tax_check
        CHECK (tax IN ('kst', 'est', 'gewst', 'ust_svz'))
    """,
    # 5. DATEV-Standardkonten (SKR03 / SKR04) für Kleinunternehmer & Personengesellschaften/Einzelunternehmer
    """
    INSERT INTO accounts (chart, number, name, type) VALUES
        ('SKR03', '8195', 'Erlöse als Kleinunternehmer i. S. d. § 19 Abs. 1 UStG', 'revenue'),
        ('SKR04', '4185', 'Erlöse als Kleinunternehmer i. S. d. § 19 Abs. 1 UStG', 'revenue'),
        ('SKR03', '4306', 'Nicht abziehbare Vorsteuer 19 %', 'expense'),
        ('SKR04', '6348', 'Nicht abziehbare Vorsteuer 19 %', 'expense'),
        ('SKR03', '1800', 'Privatentnahmen allgemein', 'equity'),
        ('SKR04', '2100', 'Privatentnahmen allgemein', 'equity'),
        ('SKR03', '1810', 'Privatsteuern (Einkommensteuer)', 'equity'),
        ('SKR04', '2150', 'Privatsteuern (Einkommensteuer)', 'equity'),
        ('SKR03', '1890', 'Privateinlagen', 'equity'),
        ('SKR04', '2180', 'Privateinlagen', 'equity')
    ON CONFLICT (chart, number) DO NOTHING
    """,
]


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    raise RuntimeError("Nicht umkehrbar")
