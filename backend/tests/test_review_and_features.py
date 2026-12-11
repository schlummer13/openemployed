"""Unit-Tests für Code-Review-Fixes (Sicherheit, Domain, E-Rechnung) sowie Niederlassungen, Open Banking & SV-Werte."""

from __future__ import annotations

import base64
import datetime as dt
import json
from decimal import Decimal

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from app.api.encoding import safe_filename
from app.auth.passwords import decrypt_totp_secret, encrypt_totp_secret, new_totp_secret, totp, verify_totp_step
from app.auth.roles import allowed, area_for
from app.domain.lohnsteuer import WageTaxInput, wage_tax
from app.domain.payroll import PARAMS_2026, TaxProfile, payslip
from app.domain.sepa import Debit, Party, SepaError, Transfer, pain001, pain008
from app.domain.tax_rates import estimate_income_taxes
from app.domain.wage_types import absence_effect, garnishable
from app.domain.worktime import entitlement
from app.einvoice.pdf import girocode_data_uri
from app.services.bank import parse_csv
from app.services.branches import _month_keys
from app.services.masterdata import ConflictError
from app.services.open_banking import build_enable_banking_jwt, map_enable_banking_tx, map_gocardless_tx, map_wise_tx
from app.services.sv_parameters import (
    BUILTIN_YEARS,
    SvParameterError,
    parse_itsg_stammdatendatei,
    parse_sv_json_feed,
    row_to_payroll_params,
    validate_sv_params,
)
from app.services.webhooks import _is_non_global, check_target

D = Decimal


# ───────────────────────── Sicherheit & RBAC ─────────────────────────


def test_rbac_team_branches_and_fail_closed() -> None:
    # /api/team enthält sensible Steuer-/Gehaltsdaten → für employee gesperrt
    assert area_for("/api/team") == "payroll"
    assert not allowed("employee", "GET", "/api/team")
    # /api/team/directory liefert nur minimale Namensliste → für employee lesbar
    assert allowed("employee", "GET", "/api/team/directory")
    # Niederlassungen: Auswertung nur mit reports:read, Stamm-Dropdown auch für andere
    assert area_for("/api/branches/analytics") == "reports"
    assert not allowed("employee", "GET", "/api/branches/analytics")
    assert allowed("advisor", "GET", "/api/branches/analytics")
    assert allowed("employee", "GET", "/api/branches")
    # Ungemappte Pfade sind fail-closed (admin:write)
    assert area_for("/api/unknown-internal-endpoint") is None
    assert not allowed("employee", "GET", "/api/unknown-internal-endpoint")
    assert not allowed("advisor", "GET", "/api/unknown-internal-endpoint")
    assert allowed("admin", "GET", "/api/unknown-internal-endpoint")


def test_safe_filename_sanitizes_headers() -> None:
    assert "\r" not in safe_filename('foo\r\nX-Inject: 1.pdf')
    assert "\n" not in safe_filename('foo\nbar.pdf')
    assert '"' not in safe_filename('bad"name.pdf')
    assert "/" not in safe_filename("../../etc/passwd")
    assert safe_filename("   ") == "dokument.pdf"


def test_totp_encryption_and_replay_protection() -> None:
    secret = new_totp_secret()
    enc = encrypt_totp_secret(secret)
    assert enc.startswith("enc:")
    assert secret not in enc
    assert decrypt_totp_secret(enc) == secret
    # Rückwärtskompatibilität mit älteren Klartext-Geheimnissen
    assert decrypt_totp_secret(secret) == secret

    ts = 1_770_000_000
    code = totp(secret, ts)
    step = verify_totp_step(secret, code, at=ts)
    assert step is not None
    # Wiederverwendung desselben Zeitschritts wird abgelehnt (Replay-Schutz)
    assert verify_totp_step(secret, code, at=ts, last_step=step) is None


@pytest.mark.asyncio
async def test_ssrf_blocks_cgnat_and_private_ips(monkeypatch: pytest.MonkeyPatch) -> None:
    import ipaddress
    from types import SimpleNamespace

    from app.services import webhooks as wh

    assert _is_non_global(ipaddress.ip_address("100.64.0.1"))
    assert _is_non_global(ipaddress.ip_address("::ffff:127.0.0.1"))
    assert not _is_non_global(ipaddress.ip_address("1.1.1.1"))

    monkeypatch.setattr(wh, "get_settings", lambda: SimpleNamespace(is_production=True))
    for bad in ("https://100.64.0.1/hook", "https://127.0.0.1/hook", "https://[::ffff:127.0.0.1]/hook", "http://169.254.169.254/latest"):
        with pytest.raises((ValueError, ConflictError)):
            await check_target(bad)


# ───────────────────────── Fachlogik / Domain-Fixes ─────────────────────────


def test_payroll_rv_exempt_and_levies_on_one_time() -> None:
    prof = TaxProfile(tax_class=1, state="NW")
    slip_exempt = payslip(D("4000"), "regular", profile=prof, rv_exempt=True)
    assert slip_exempt.rv_ee == D("0.00")
    assert slip_exempt.rv_er == D("0.00")

    # U1/U2/Insolvenzgeldumlage dürfen Einmalzahlungen (one_time) nicht belasten (§ 7 Abs. 2 AAG)
    slip_regular = payslip(D("4000"), "regular", profile=prof)
    slip_bonus = payslip(D("4000"), "regular", profile=prof, one_time=D("2000"))
    assert slip_bonus.levies == slip_regular.levies


def test_lohnsteuer_sonstb_respects_allowance() -> None:
    base = wage_tax(WageTaxInput(year=2026, monthly_wage=D("4000"), one_time=D("3000"), annual_regular=D("48000")))
    with_freib = wage_tax(
        WageTaxInput(year=2026, monthly_wage=D("4000"), one_time=D("3000"), annual_regular=D("48000"), allowance_month=D("500"))
    )
    assert with_freib.lst_one_time <= base.lst_one_time


def test_burlg_same_year_entry_and_exit_under_six_months() -> None:
    # Eintritt 01.02., Austritt 15.07. -> Wartezeit von 6 Monaten nicht erfüllt -> 5/12 statt Vollanspruch
    res = entitlement(2026, D("24"), entry=dt.date(2026, 2, 1), exit_=dt.date(2026, 7, 15))
    assert res["days"] == D("10")
    assert "5/12" in str(res["rule"])


def test_efzg_sick_leave_bridges_weekend_and_garnishment_monotonic() -> None:
    # Fr 27.02. bis Fr 06.03. + Mo 09.03. bis Fr 24.04. -> durchgehend > 42 Kalendertage
    absences = [
        {"kind": "sick", "start_date": dt.date(2026, 2, 23), "end_date": dt.date(2026, 3, 27)},
        {"kind": "sick", "start_date": dt.date(2026, 3, 30), "end_date": dt.date(2026, 4, 20)},
    ]
    eff = absence_effect(absences, dt.date(2026, 4, 1), dt.date(2026, 4, 30))
    assert eff.unpaid_days > 0

    # Pfändungstabelle: kein Sprung nach unten zwischen 4766,99 und 4770,00 €
    g1 = garnishable(D("4766.99"), dependents=0)
    g2 = garnishable(D("4768.00"), dependents=0)
    g3 = garnishable(D("4770.00"), dependents=0)
    assert g1 <= g2 <= g3


def test_sepa_pmtinfid_length_and_scheme_validation() -> None:
    debtor = Party("Beispiel GmbH", "DE89370400440532013000", "COBADEFFXXX")
    long_msg_id = "X" * 35
    now = dt.datetime(2026, 11, 15, 10, 0, 0, tzinfo=dt.UTC)
    xml = pain001(
        debtor=debtor,
        transfers=[Transfer(Party("Lieferant", "DE89370400440532013000"), D("10.00"), "RE-1", "E2E-1")],
        execution_date=dt.date(2026, 11, 20),
        msg_id=long_msg_id,
        created=now,
    )
    assert "<PmtInfId>" in xml
    pmt_id = xml.split("<PmtInfId>")[1].split("</PmtInfId>")[0]
    assert len(pmt_id) <= 35

    with pytest.raises(SepaError):
        pain008(
            creditor=debtor,
            creditor_id="DE98ZZZ09999999999",
            debits=[Debit(Party("Kunde", "DE89370400440532013000"), D("10.00"), "RE-1", "E2E-1", "M-1", dt.date(2026, 1, 1), "FRST")],
            collection_date=dt.date(2026, 11, 20),
            msg_id="MSG-1",
            created=now,
            scheme="INVALID",
        )


def test_loss_carryforward_70_vs_60_percent_window() -> None:
    # 2026: 70 % über 1 Mio. € (§ 10d Abs. 2 EStG Wachstumschancengesetz)
    t2026 = estimate_income_taxes(
        year=2026, revenue=D("2000000"), expense=D("0"), deductible=D("0"),
        trade_tax_multiplier=D("440"), is_ug=True, tax_loss_carryforward=D("2000000"),
    )
    # 2028: wieder 60 % über 1 Mio. €
    t2028 = estimate_income_taxes(
        year=2028, revenue=D("2000000"), expense=D("0"), deductible=D("0"),
        trade_tax_multiplier=D("440"), is_ug=True, tax_loss_carryforward=D("2000000"),
    )
    assert t2026.taxable_income == D("300000.00")
    assert t2028.taxable_income == D("400000.00")


def test_girocode_skips_non_eur_currency() -> None:
    snap_eur = {
        "currency": "EUR", "kind": "invoice",
        "seller": {"legal_name": "Test GmbH", "iban": "DE89370400440532013000", "bic": "COBADEFFXXX"},
        "totals": {"gross": "119.00"},
    }
    snap_usd = {**snap_eur, "currency": "USD"}
    assert girocode_data_uri(snap_eur, "RE-2026-00001") is not None
    assert girocode_data_uri(snap_usd, "RE-2026-00002") is None


# ───────────────────────── Feature 1: Niederlassungen ─────────────────────────


def test_branch_month_keys() -> None:
    assert _month_keys(dt.date(2026, 11, 1), dt.date(2027, 2, 15)) == ["2026-11", "2026-12", "2027-01", "2027-02"]


# ───────────────────────── Feature 2: Open Banking (N26, Revolut, Wise) ─────────────────────────


def test_enable_banking_jwt_signing_and_claims() -> None:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    jwt = build_enable_banking_jwt("app-uuid-123", pem, now=1_770_000_000, ttl=300)
    hdr_b64, pay_b64, sig_b64 = jwt.split(".")
    pad = lambda s: s + "=" * (-len(s) % 4)  # noqa: E731
    header = json.loads(base64.urlsafe_b64decode(pad(hdr_b64)))
    payload = json.loads(base64.urlsafe_b64decode(pad(pay_b64)))
    assert header == {"typ": "JWT", "alg": "RS256", "kid": "app-uuid-123"}
    assert payload["iss"] == "enablebanking.com"
    assert payload["aud"] == "api.enablebanking.com"
    assert payload["exp"] == 1_770_000_300
    # Signatur kryptografisch mit Public Key prüfen
    private_key.public_key().verify(
        base64.urlsafe_b64decode(pad(sig_b64)),
        f"{hdr_b64}.{pay_b64}".encode("ascii"),
        padding.PKCS1v15(),
        hashes.SHA256(),
    )


def test_open_banking_transaction_mappers_and_n26_csv() -> None:
    eb_debit = map_enable_banking_tx(
        {
            "status": "BOOK",
            "entry_reference": "EB-1",
            "booking_date": "2026-12-01",
            "credit_debit_indicator": "DBIT",
            "transaction_amount": {"amount": "49.90", "currency": "EUR"},
            "creditor": {"name": "Hetzner Online GmbH"},
            "creditor_account": {"iban": "DE89 3704 0044 0532 0130 00"},
            "remittance_information": ["Rechnung R0012345"],
        },
        "DE12100110012621234567",
    )
    assert eb_debit is not None
    assert eb_debit["amount"] == D("-49.90")
    assert eb_debit["counterparty"] == "Hetzner Online GmbH"
    assert eb_debit["counterparty_iban"] == "DE89370400440532013000"
    assert map_enable_banking_tx({"status": "PDNG", "booking_date": "2026-12-01", "transaction_amount": {"amount": "10"}}, None) is None

    gc_credit = map_gocardless_tx(
        {
            "internalTransactionId": "GC-99",
            "bookingDate": "2026-12-02",
            "transactionAmount": {"amount": "1190.00", "currency": "EUR"},
            "debtorName": "Musterkunde GmbH",
            "debtorAccount": {"iban": "DE44500105175407324931"},
            "remittanceInformationUnstructured": "RE-2026-00042",
        },
        "DE12100110012621234567",
    )
    assert gc_credit is not None
    assert gc_credit["amount"] == D("1190.00")
    assert gc_credit["reference"] == "RE-2026-00042"

    wise_debit = map_wise_tx(
        {
            "type": "DEBIT",
            "date": "2026-12-03T10:00:00Z",
            "amount": {"value": "25.00", "currency": "EUR"},
            "referenceNumber": "TRANSFER-777",
            "details": {"recipient": {"name": "Cloudflare Inc."}, "paymentReference": "Invoice CF-1"},
        },
        "BE68539007547034",
    )
    assert wise_debit is not None
    assert wise_debit["amount"] == D("-25.00")
    assert wise_debit["counterparty"] == "Cloudflare Inc."

    # N26 CSV (englisch & deutsch)
    n26_en = b'Booking Date,Value Date,Partner Name,Partner Iban,Type,Payment Reference,Account Name,Amount (EUR)\n2026-12-04,2026-12-04,Acme GmbH,DE89370400440532013000,Credit Transfer,RE-2026-00010,Main,238.00\n'
    rows = parse_csv(n26_en)
    assert len(rows) == 1
    assert rows[0]["amount"] == D("238.00")
    assert rows[0]["counterparty"] == "Acme GmbH"
    assert rows[0]["reference"] == "RE-2026-00010"


# ───────────────────────── Feature 3: Automatische SV-Werte ─────────────────────────


def test_sv_parameters_validation_and_2027_payroll() -> None:
    p2027_raw = validate_sv_params(BUILTIN_YEARS[2027])
    assert p2027_raw["bbg_rv_month"] == D("8850.00")
    assert p2027_raw["bbg_kv_month"] == D("6375.00")
    assert p2027_raw["minijob_limit"] == D("633.00")
    assert p2027_raw["minimum_wage"] == D("14.60")

    # Plausibilitätsprüfung lehnt manipulierte/fehlerhafte Werte ab
    with pytest.raises(SvParameterError):
        validate_sv_params({**BUILTIN_YEARS[2027], "rv_rate": "99.0"})
    with pytest.raises(SvParameterError):
        validate_sv_params({**BUILTIN_YEARS[2027], "bbg_kv_month": "9999.00", "bbg_rv_month": "8000.00"})

    # 2027-Abrechnung funktioniert mit dynamischen SV-Werten (inkl. 633 € Minijob)
    p2027 = row_to_payroll_params(p2027_raw)
    mini = payslip(D("630.00"), "minijob", profile=TaxProfile(), p=p2027)
    assert mini.gross == D("630.00")
    with pytest.raises(ValueError):
        payslip(D("630.00"), "minijob", profile=TaxProfile(), p=PARAMS_2026)  # 2026 Grenze 603 €
    reg_2027 = payslip(D("7000.00"), "regular", profile=TaxProfile(tax_class=1), p=p2027)
    assert reg_2027.sv_base_kv == D("6375.00")
    assert any("PAP 2026" in n for n in reg_2027.notes)


def test_sv_json_feed_and_itsg_xml_parsing() -> None:
    feed = json.dumps({
        "years": {"2028": {**{k: str(v) for k, v in BUILTIN_YEARS[2027].items() if k != "year"}, "bbg_rv_month": "9100.00"}},
        "insurers": [{"betriebsnummer": "15027365", "name": "Techniker Krankenkasse (TK)", "kv_additional_rate": "2.75"}],
    }).encode("utf-8")
    years, insurers = parse_sv_json_feed(feed)
    assert years[0]["year"] == 2028 and years[0]["bbg_rv_month"] == D("9100.00")
    assert insurers[0]["betriebsnummer"] == "15027365" and insurers[0]["kv_additional_rate"] == D("2.75")

    itsg_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <Stammdatendatei xmlns="XSV:/XMLSchema/AG-Verfahren">
      <Krankenkasse>
        <BBNR>15027365</BBNR>
        <Name>Techniker Krankenkasse (TK)</Name>
        <Zusatzbeitragssatz>2,85</Zusatzbeitragssatz>
        <U1_Satz>1,40</U1_Satz>
        <U2_Satz>0,44</U2_Satz>
        <Gueltig_ab>2027-01-01</Gueltig_ab>
      </Krankenkasse>
      <Rechengroessen jahr="2028">
        <BBG_RV_Monat>9150,00</BBG_RV_Monat>
        <BBG_KV_Monat>6550,00</BBG_KV_Monat>
        <Minijob_Grenze>650,00</Minijob_Grenze>
        <Mindestlohn>15,00</Mindestlohn>
      </Rechengroessen>
    </Stammdatendatei>"""
    xml_years, xml_insurers = parse_itsg_stammdatendatei(itsg_xml)
    assert len(xml_insurers) == 1
    assert xml_insurers[0]["kv_additional_rate"] == D("2.85")
    assert xml_insurers[0]["u1_rate"] == D("1.40")
    assert len(xml_years) == 1
    assert xml_years[0]["year"] == 2028 and xml_years[0]["bbg_rv_month"] == D("9150.00")
