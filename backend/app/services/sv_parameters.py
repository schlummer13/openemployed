"""Dynamische Sozialversicherungswerte & Krankenkassen-Zusatzbeiträge (ohne Code-Update aktualisierbar).

Quellen (kombiniert):
1. Datenbank-Tabelle ``sv_parameters`` (vorbefüllt mit den amtlichen Werten 2026 & 2027).
2. Automatischer Abruf über konfigurierbare HTTPS-Quelle (``SV_VALUES_URL``):
   - Strukturierter JSON-Feed (z. B. eigener oder Community-SV-Feed mit Jahres-Rechengrößen & Kassen)
   - Amtliche ITSG / GKV-AG Stammdatendatei (§ 98a SGB IV, XML) – per URL oder direktem Datei-Upload.
3. Automatische Prüfung der BMF-Programmablaufplan-Übersicht (``bmf-steuerrechner.de``) auf neu veröffentlichte
   Lohnsteuer-PAP-Jahre.

Jede importierte Quelle wird mit strengen Plausibilitätsgrenzen geprüft, per SHA-256 protokolliert und erst danach
übernommen.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any
from uuid import UUID

import httpx
from lxml import etree
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.config import get_settings
from app.domain.lohnsteuer import available_years as pap_available_years
from app.domain.payroll import PARAMS_2026, PayrollParams
from app.services import audit
from app.services.webhooks import check_target

log = logging.getLogger("openemployed.sv_parameters")
D = Decimal

BMF_PAP_INDEX_URL = "https://www.bmf-steuerrechner.de/xml-pseudocodes.xhtml"
TIMEOUT = 20.0
MAX_FEED_BYTES = 10 * 1024 * 1024  # 10 MB (ITSG-XML kann einige MB groß sein)


class SvParameterError(ValueError):
    """Fehler beim Laden, Prüfen oder Parsen von Sozialversicherungswerten."""


# Amtliche Ausgangswerte (2026 & 2027 nach SV-Rechengrößenverordnung / MiLoG)
BUILTIN_YEARS: dict[int, dict[str, Any]] = {
    2026: {
        "year": 2026,
        "bbg_rv_month": D("8450.00"),
        "bbg_kv_month": D("5812.50"),
        "rv_rate": D("18.600"),
        "av_rate": D("2.600"),
        "kv_rate": D("14.600"),
        "kv_additional_rate": D("2.900"),
        "pv_rate": D("3.600"),
        "pv_childless_surcharge": D("0.600"),
        "pv_child_reduction": D("0.250"),
        "pv_saxony_extra_employee": D("0.500"),
        "u1_rate": D("0.000"),
        "u2_rate": D("0.220"),
        "insolvency_levy": D("0.150"),
        "minijob_limit": D("603.00"),
        "midijob_upper": D("2000.00"),
        "midijob_factor": D("0.6619"),
        "minimum_wage": D("13.90"),
        "basic_allowance": D("12348.00"),
        "solz_threshold_single": D("20350.00"),
        "source": "builtin",
        "verified": True,
    },
    2027: {
        "year": 2027,
        "bbg_rv_month": D("8850.00"),
        "bbg_kv_month": D("6375.00"),
        "rv_rate": D("18.600"),
        "av_rate": D("2.600"),
        "kv_rate": D("14.600"),
        "kv_additional_rate": D("2.900"),
        "pv_rate": D("3.600"),
        "pv_childless_surcharge": D("0.600"),
        "pv_child_reduction": D("0.250"),
        "pv_saxony_extra_employee": D("0.500"),
        "u1_rate": D("0.000"),
        "u2_rate": D("0.220"),
        "insolvency_levy": D("0.150"),
        "minijob_limit": D("633.00"),
        "midijob_upper": D("2000.00"),
        "midijob_factor": D("0.6619"),
        "minimum_wage": D("14.60"),
        "basic_allowance": D("12564.00"),
        "solz_threshold_single": D("20350.00"),
        "source": "builtin",
        "verified": True,
    },
}

# Gängige gesetzliche Krankenkassen (Startbestand; wird durch ITSG-Stammdatendatei XML automatisch aktualisiert)
BUILTIN_INSURERS: list[dict[str, Any]] = [
    {"betriebsnummer": "15027365", "name": "Techniker Krankenkasse (TK)", "kv_additional_rate": D("2.690")},
    {"betriebsnummer": "42938966", "name": "BARMER", "kv_additional_rate": D("3.290")},
    {"betriebsnummer": "95005921", "name": "DAK-Gesundheit", "kv_additional_rate": D("3.200")},
    {"betriebsnummer": "82829086", "name": "AOK Bayern", "kv_additional_rate": D("2.690")},
    {"betriebsnummer": "61217121", "name": "AOK Baden-Württemberg", "kv_additional_rate": D("2.990")},
    {"betriebsnummer": "35382142", "name": "AOK PLUS", "kv_additional_rate": D("3.100")},
    {"betriebsnummer": "29137937", "name": "AOK NordWest", "kv_additional_rate": D("2.990")},
    {"betriebsnummer": "34507120", "name": "AOK Rheinland/Hamburg", "kv_additional_rate": D("2.990")},
    {"betriebsnummer": "10583001", "name": "IKK classic", "kv_additional_rate": D("3.400")},
    {"betriebsnummer": "48041566", "name": "hkk Krankenkasse", "kv_additional_rate": D("2.590")},
    {"betriebsnummer": "98000006", "name": "Knappschaft", "kv_additional_rate": D("4.300")},
    {"betriebsnummer": "54261646", "name": "BKK firmus", "kv_additional_rate": D("2.180")},
    {"betriebsnummer": "15482246", "name": "KKH Kaufmännische Krankenkasse", "kv_additional_rate": D("3.780")},
]

SV_COLUMNS = (
    "year", "bbg_rv_month", "bbg_kv_month", "rv_rate", "av_rate", "kv_rate", "kv_additional_rate", "pv_rate",
    "pv_childless_surcharge", "pv_child_reduction", "pv_saxony_extra_employee", "u1_rate", "u2_rate",
    "insolvency_levy", "minijob_limit", "midijob_upper", "midijob_factor", "minimum_wage", "basic_allowance",
    "solz_threshold_single",
)

# Plausibilitätsgrenzen gegen fehlerhafte oder manipulierte Feeds
PLAUSIBILITY: dict[str, tuple[Decimal, Decimal]] = {
    "bbg_rv_month": (D("5000"), D("25000")),
    "bbg_kv_month": (D("3500"), D("20000")),
    "rv_rate": (D("10"), D("30")),
    "av_rate": (D("0.5"), D("10")),
    "kv_rate": (D("10"), D("25")),
    "kv_additional_rate": (D("0"), D("10")),
    "pv_rate": (D("1"), D("10")),
    "pv_childless_surcharge": (D("0"), D("3")),
    "pv_child_reduction": (D("0"), D("2")),
    "pv_saxony_extra_employee": (D("0"), D("3")),
    "u1_rate": (D("0"), D("8")),
    "u2_rate": (D("0"), D("5")),
    "insolvency_levy": (D("0"), D("2")),
    "minijob_limit": (D("400"), D("2000")),
    "midijob_upper": (D("1000"), D("5000")),
    "midijob_factor": (D("0.3"), D("1.0")),
    "minimum_wage": (D("10"), D("40")),
    "basic_allowance": (D("8000"), D("30000")),
    "solz_threshold_single": (D("10000"), D("60000")),
}


def _dec(val: Any, field: str) -> Decimal:
    try:
        s = str(val).strip().replace(",", ".")
        return D(s)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise SvParameterError(f"Feld {field} ist keine gültige Zahl: {val!r}") from exc


def compute_midijob_factor(rv: Decimal, av: Decimal, kv: Decimal, kv_add: Decimal, pv: Decimal) -> Decimal:
    total = rv + av + kv + kv_add + pv
    if total <= 0:
        raise SvParameterError("Gesamtsozialversicherungsbeitragssatz muss positiv sein")
    return (D(28) / total).quantize(D("0.0001"), rounding=ROUND_HALF_UP)


def validate_sv_params(raw: dict[str, Any], *, year: int | None = None) -> dict[str, Any]:
    """Validiert und normalisiert einen Jahresdatensatz gegen strenge Plausibilitätsgrenzen."""
    y = int(year if year is not None else raw.get("year") or 0)
    if not (2024 <= y <= 2050):
        raise SvParameterError(f"Jahr außerhalb des zulässigen Bereichs (2024–2050): {y}")
    base = BUILTIN_YEARS.get(y) or BUILTIN_YEARS[max(BUILTIN_YEARS)]
    out: dict[str, Any] = {"year": y}
    for k, (lo, hi) in PLAUSIBILITY.items():
        if k == "midijob_factor" and raw.get(k) in (None, ""):
            continue
        val = _dec(raw[k], k) if raw.get(k) not in (None, "") else D(base[k])
        if not (lo <= val <= hi):
            raise SvParameterError(f"Wert für {k} ({val}) außerhalb der Plausibilitätsgrenzen ({lo}–{hi})")
        out[k] = val
    if "midijob_factor" not in out:
        out["midijob_factor"] = compute_midijob_factor(
            out["rv_rate"], out["av_rate"], out["kv_rate"], out["kv_additional_rate"], out["pv_rate"]
        )
    if out["bbg_kv_month"] > out["bbg_rv_month"]:
        raise SvParameterError("BBG KV/PV darf nicht höher als BBG RV/AV sein")
    if out["minijob_limit"] >= out["midijob_upper"]:
        raise SvParameterError("Minijob-Grenze muss kleiner als die Midijob-Obergrenze sein")
    return out


def row_to_payroll_params(row: dict[str, Any]) -> PayrollParams:
    """Erzeugt ein ``PayrollParams``-Objekt für die Lohnberechnung aus einer DB-Zeile."""
    return PayrollParams(
        year=int(row["year"]),
        basic_allowance=D(row["basic_allowance"]),
        solz_free_limit=D(row["solz_threshold_single"]),
        pv_child_reduction=D(row["pv_child_reduction"]),
        pv_saxony_extra_employee=D(row["pv_saxony_extra_employee"]),
        rv_rate=D(row["rv_rate"]),
        av_rate=D(row["av_rate"]),
        kv_rate=D(row["kv_rate"]),
        kv_additional_rate=D(row["kv_additional_rate"]),
        pv_rate=D(row["pv_rate"]),
        pv_childless_surcharge=D(row["pv_childless_surcharge"]),
        bbg_rv_month=D(row["bbg_rv_month"]),
        bbg_kv_month=D(row["bbg_kv_month"]),
        insolvency_levy=D(row["insolvency_levy"]),
        u1_rate=D(row["u1_rate"]),
        u2_rate=D(row["u2_rate"]),
        minijob_limit=D(row["minijob_limit"]),
        midijob_upper=D(row["midijob_upper"]),
        minimum_wage=D(row["minimum_wage"]),
    )


# ───────────────────────── Parser für JSON-Feeds & ITSG-XML ─────────────────────────


def parse_sv_json_feed(payload: bytes) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Parst einen JSON-Feed mit ``years`` (Dict oder Liste) und optional ``insurers`` (Krankenkassen)."""
    try:
        doc = json.loads(payload.decode("utf-8"))
    except Exception as exc:
        raise SvParameterError(f"JSON-Feed nicht lesbar: {exc}") from exc
    if not isinstance(doc, dict):
        raise SvParameterError("JSON-Feed muss ein Objekt sein")

    years_out: list[dict[str, Any]] = []
    raw_years = doc.get("years")
    if isinstance(raw_years, dict):
        for yk, entry in raw_years.items():
            if isinstance(entry, dict):
                years_out.append(validate_sv_params(entry, year=int(yk)))
    elif isinstance(raw_years, list):
        for entry in raw_years:
            if isinstance(entry, dict):
                years_out.append(validate_sv_params(entry))
    elif "year" in doc:
        years_out.append(validate_sv_params(doc))

    insurers_out: list[dict[str, Any]] = []
    for ins in doc.get("insurers") or []:
        if not isinstance(ins, dict):
            continue
        bnr = re.sub(r"\D", "", str(ins.get("betriebsnummer") or ""))
        name = str(ins.get("name") or "").strip()
        if len(bnr) != 8 or not name:
            continue
        kv_add = _dec(ins.get("kv_additional_rate"), "kv_additional_rate")
        if not (D("0") <= kv_add <= D("10")):
            continue
        u1 = _dec(ins["u1_rate"], "u1_rate") if ins.get("u1_rate") not in (None, "") else None
        u2 = _dec(ins["u2_rate"], "u2_rate") if ins.get("u2_rate") not in (None, "") else None
        valid_from = dt.date.fromisoformat(str(ins["valid_from"])[:10]) if ins.get("valid_from") else dt.date.today()  # noqa: DTZ011
        insurers_out.append({
            "betriebsnummer": bnr, "name": name[:200], "kv_additional_rate": kv_add,
            "u1_rate": u1, "u2_rate": u2, "valid_from": valid_from,
        })
    if not years_out and not insurers_out:
        raise SvParameterError("JSON-Feed enthält weder Jahreswerte noch Krankenkassensätze")
    return years_out, insurers_out


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def parse_itsg_stammdatendatei(xml_bytes: bytes) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Parst eine amtliche ITSG / GKV-AG Stammdatendatei (§ 98a SGB IV) oder generische SV-XML.

    Extrahiert:
    - Krankenkassen mit Betriebsnummer (``BBNR``/``Betriebsnummer``), Namen und individuellem Zusatzbeitragssatz
      (``Zusatzbeitragssatz`` / ``Zusatzbeitrag``) sowie optional U1/U2-Umlagesätzen.
    - Sofern in der XML enthalten, auch Jahres-Rechengrößen (BBG RV/KV, Beitragssätze, Minijob-Grenze).
    """
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False)
    try:
        root = etree.fromstring(xml_bytes, parser)
    except etree.XMLSyntaxError as exc:
        raise SvParameterError(f"XML-Datei nicht lesbar: {exc}") from exc

    insurers: dict[str, dict[str, Any]] = {}
    years: list[dict[str, Any]] = []

    def _find_text(el: Any, names: tuple[str, ...]) -> str | None:
        want = {n.lower() for n in names}
        for child in el.iter():
            if _local(str(child.tag)).lower() in want and child.text and child.text.strip():
                return str(child.text).strip()
        return None

    for el in root.iter():
        tag = _local(str(el.tag)).lower()
        # 1) Krankenkassen-Einträge (ITSG Stammdatendatei / GKV-AG)
        if tag in ("krankenkasse", "einzugsstelle", "kasse", "insurer"):
            bnr_raw = _find_text(el, ("bbnr", "betriebsnummer", "bnr", "bbnr_kasse", "bbnr_ezst"))
            name = _find_text(el, ("name", "bezeichnung", "kassenname", "kurzname", "name_1"))
            rate_raw = _find_text(el, ("zusatzbeitragssatz", "zusatzbeitrag", "kv_additional_rate", "zbs"))
            if bnr_raw and name and rate_raw:
                bnr = re.sub(r"\D", "", bnr_raw)
                if len(bnr) == 8:
                    try:
                        rate = _dec(rate_raw, "zusatzbeitragssatz")
                    except SvParameterError:
                        continue
                    if D("0") <= rate <= D("10"):
                        u1_raw = _find_text(el, ("u1_satz", "u1_normal", "u1_rate", "umlagesatz_u1"))
                        u2_raw = _find_text(el, ("u2_satz", "u2_rate", "umlagesatz_u2"))
                        vf_raw = _find_text(el, ("gueltig_ab", "valid_from", "beginn"))
                        vf = dt.date.today()  # noqa: DTZ011
                        if vf_raw:
                            for fmt in ("%Y-%m-%d", "%Y%m%d", "%d.%m.%Y"):
                                try:
                                    vf = dt.datetime.strptime(vf_raw[:10], fmt).date()  # noqa: DTZ007
                                    break
                                except ValueError:
                                    continue
                        u1 = _dec(u1_raw, "u1") if u1_raw else None
                        u2 = _dec(u2_raw, "u2") if u2_raw else None
                        prev = insurers.get(bnr)
                        if prev is None or vf >= prev["valid_from"]:
                            insurers[bnr] = {
                                "betriebsnummer": bnr, "name": name[:200], "kv_additional_rate": rate,
                                "u1_rate": u1 if u1 is not None and D(0) <= u1 <= D(8) else None,
                                "u2_rate": u2 if u2 is not None and D(0) <= u2 <= D(5) else None,
                                "valid_from": vf,
                            }
        # 2) Jahres-Rechengrößen (falls in XML vorhanden)
        elif tag in ("rechengroessen", "sv_parameter", "sv_parameters", "beitragssaetze", "jahr"):
            y_raw = el.get("jahr") or el.get("year") or _find_text(el, ("jahr", "year", "kalenderjahr"))
            if not y_raw or not re.fullmatch(r"20[2-4][0-9]", y_raw.strip()):
                continue
            mapping: dict[str, tuple[str, ...]] = {
                "bbg_rv_month": ("bbg_rv_monat", "bbg_rv_month", "bbg_rv"),
                "bbg_kv_month": ("bbg_kv_monat", "bbg_kv_month", "bbg_kv"),
                "rv_rate": ("rv_satz", "rv_rate", "beitragssatz_rv"),
                "av_rate": ("av_satz", "av_rate", "beitragssatz_av", "alv_satz"),
                "kv_rate": ("kv_satz", "kv_rate", "beitragssatz_kv"),
                "kv_additional_rate": ("kv_zusatzbeitrag", "kv_additional_rate", "durchschnittlicher_zusatzbeitrag"),
                "pv_rate": ("pv_satz", "pv_rate", "beitragssatz_pv"),
                "insolvency_levy": ("insolvenzgeldumlage", "insolvency_levy", "u3_satz"),
                "minijob_limit": ("minijob_grenze", "minijob_limit", "geringfuegigkeitsgrenze"),
                "midijob_upper": ("midijob_obergrenze", "midijob_upper"),
                "minimum_wage": ("mindestlohn", "minimum_wage"),
                "basic_allowance": ("grundfreibetrag", "basic_allowance"),
            }
            extracted: dict[str, Any] = {"year": int(y_raw.strip())}
            found_any = False
            for key, aliases in mapping.items():
                v = _find_text(el, aliases)
                if v is not None:
                    extracted[key] = v
                    found_any = True
            if found_any:
                years.append(validate_sv_params(extracted))

    if not years and not insurers:
        raise SvParameterError("In der XML-Datei wurden keine gültigen ITSG-Krankenkassen oder SV-Rechengrößen gefunden")
    return years, list(insurers.values())


# ───────────────────────── Datenbank-Operationen ─────────────────────────


_DEFAULTS_SEEDED = False


def reset_defaults_cache() -> None:
    """Nur für Tests: setzt das einmalige Seeding-Flag zurück."""
    global _DEFAULTS_SEEDED
    _DEFAULTS_SEEDED = False


async def ensure_defaults(conn: AsyncConnection) -> None:
    """Legt fehlende Basisjahre (2026, 2027) und Standard-Krankenkassen einmalig pro Prozess idempotent an (B4)."""
    global _DEFAULTS_SEEDED
    if _DEFAULTS_SEEDED:
        return
    for data in BUILTIN_YEARS.values():
        await conn.execute(
            text(
                "INSERT INTO sv_parameters (year, bbg_rv_month, bbg_kv_month, rv_rate, av_rate, kv_rate, kv_additional_rate, "
                "pv_rate, pv_childless_surcharge, pv_child_reduction, pv_saxony_extra_employee, u1_rate, u2_rate, "
                "insolvency_levy, minijob_limit, midijob_upper, midijob_factor, minimum_wage, basic_allowance, "
                "solz_threshold_single, source, verified, updated_by) "
                "VALUES (:year, :bbg_rv_month, :bbg_kv_month, :rv_rate, :av_rate, :kv_rate, :kv_additional_rate, "
                ":pv_rate, :pv_childless_surcharge, :pv_child_reduction, :pv_saxony_extra_employee, :u1_rate, :u2_rate, "
                ":insolvency_levy, :minijob_limit, :midijob_upper, :midijob_factor, :minimum_wage, :basic_allowance, "
                ":solz_threshold_single, :source, :verified, 'system') ON CONFLICT (year) DO NOTHING"
            ),
            data,
        )
    for ins in BUILTIN_INSURERS:
        await conn.execute(
            text(
                "INSERT INTO health_insurer_rates (betriebsnummer, name, kv_additional_rate, source) "
                "VALUES (:betriebsnummer, :name, :kv_additional_rate, 'builtin') ON CONFLICT (betriebsnummer) DO NOTHING"
            ),
            ins,
        )
    _DEFAULTS_SEEDED = True


async def list_all(conn: AsyncConnection) -> list[dict[str, Any]]:
    await ensure_defaults(conn)
    rows = (await conn.execute(text("SELECT * FROM sv_parameters ORDER BY year DESC"))).mappings().all()
    return [dict(r) for r in rows]


async def get_row_for_year(conn: AsyncConnection, year: int) -> dict[str, Any]:
    await ensure_defaults(conn)
    row = (
        await conn.execute(
            text("SELECT * FROM sv_parameters WHERE year <= :y ORDER BY year DESC LIMIT 1"),
            {"y": year},
        )
    ).mappings().one_or_none()
    if row is not None:
        return dict(row)
    return dict(BUILTIN_YEARS.get(year) or BUILTIN_YEARS[max(BUILTIN_YEARS)])


async def get_for_year(conn: AsyncConnection, year: int) -> PayrollParams:
    """Lädt die SV-Parameter für das gewünschte Jahr aus der Datenbank (Fallback: letztes bekanntes Jahr <= year)."""
    try:
        row = await get_row_for_year(conn, year)
        p = row_to_payroll_params(row)
        # Jahr auf angefordertes Abrechnungsjahr setzen (wichtig für Altersprüfung PV-Kinderlosenzuschlag)
        if p.year != year:
            return PayrollParams(**(p.__dict__ | {"year": year}))
        return p
    except Exception:
        log.debug("Fallback auf eingebaute SV-Parameter für %s", year, exc_info=True)
        return PARAMS_2026


async def save_year(
    conn: AsyncConnection,
    year: int,
    data: dict[str, Any],
    *,
    actor: str,
    tenant_id: UUID,
    source: str = "manual",
    source_url: str | None = None,
    source_sha256: str | None = None,
    verified: bool = True,
) -> dict[str, Any]:
    clean = validate_sv_params(data, year=year)
    params = clean | {
        "source": source[:80],
        "source_url": source_url,
        "source_sha256": source_sha256,
        "verified": verified,
        "actor": actor[:200],
    }
    await conn.execute(
        text(
            "INSERT INTO sv_parameters (year, bbg_rv_month, bbg_kv_month, rv_rate, av_rate, kv_rate, kv_additional_rate, "
            "pv_rate, pv_childless_surcharge, pv_child_reduction, pv_saxony_extra_employee, u1_rate, u2_rate, "
            "insolvency_levy, minijob_limit, midijob_upper, midijob_factor, minimum_wage, basic_allowance, "
            "solz_threshold_single, source, source_url, source_sha256, fetched_at, verified, updated_by, updated_at) "
            "VALUES (:year, :bbg_rv_month, :bbg_kv_month, :rv_rate, :av_rate, :kv_rate, :kv_additional_rate, "
            ":pv_rate, :pv_childless_surcharge, :pv_child_reduction, :pv_saxony_extra_employee, :u1_rate, :u2_rate, "
            ":insolvency_levy, :minijob_limit, :midijob_upper, :midijob_factor, :minimum_wage, :basic_allowance, "
            ":solz_threshold_single, :source, :source_url, :source_sha256, now(), :verified, :actor, now()) "
            "ON CONFLICT (year) DO UPDATE SET "
            "bbg_rv_month = EXCLUDED.bbg_rv_month, bbg_kv_month = EXCLUDED.bbg_kv_month, rv_rate = EXCLUDED.rv_rate, "
            "av_rate = EXCLUDED.av_rate, kv_rate = EXCLUDED.kv_rate, kv_additional_rate = EXCLUDED.kv_additional_rate, "
            "pv_rate = EXCLUDED.pv_rate, pv_childless_surcharge = EXCLUDED.pv_childless_surcharge, "
            "pv_child_reduction = EXCLUDED.pv_child_reduction, pv_saxony_extra_employee = EXCLUDED.pv_saxony_extra_employee, "
            "u1_rate = EXCLUDED.u1_rate, u2_rate = EXCLUDED.u2_rate, insolvency_levy = EXCLUDED.insolvency_levy, "
            "minijob_limit = EXCLUDED.minijob_limit, midijob_upper = EXCLUDED.midijob_upper, "
            "midijob_factor = EXCLUDED.midijob_factor, minimum_wage = EXCLUDED.minimum_wage, "
            "basic_allowance = EXCLUDED.basic_allowance, solz_threshold_single = EXCLUDED.solz_threshold_single, "
            "source = EXCLUDED.source, source_url = EXCLUDED.source_url, source_sha256 = EXCLUDED.source_sha256, "
            "fetched_at = now(), verified = EXCLUDED.verified, updated_by = EXCLUDED.updated_by, updated_at = now()"
        ),
        params,
    )
    await audit.record(
        conn, tenant_id=tenant_id, actor=actor, action="sv_parameters.updated", entity_type="sv_parameters",
        entity_id=str(year), after={"year": year, "source": source, "sha256": source_sha256},
    )
    return await get_row_for_year(conn, year)


async def upsert_insurers(conn: AsyncConnection, insurers: list[dict[str, Any]], *, source: str) -> int:
    count = 0
    for ins in insurers:
        await conn.execute(
            text(
                "INSERT INTO health_insurer_rates (betriebsnummer, name, kv_additional_rate, u1_rate, u2_rate, valid_from, "
                "source, updated_at) VALUES (:betriebsnummer, :name, :kv_additional_rate, :u1_rate, :u2_rate, :valid_from, "
                ":source, now()) ON CONFLICT (betriebsnummer) DO UPDATE SET name = EXCLUDED.name, "
                "kv_additional_rate = EXCLUDED.kv_additional_rate, u1_rate = COALESCE(EXCLUDED.u1_rate, health_insurer_rates.u1_rate), "
                "u2_rate = COALESCE(EXCLUDED.u2_rate, health_insurer_rates.u2_rate), valid_from = EXCLUDED.valid_from, "
                "source = EXCLUDED.source, updated_at = now()"
            ),
            {
                "betriebsnummer": ins["betriebsnummer"],
                "name": ins["name"],
                "kv_additional_rate": ins["kv_additional_rate"],
                "u1_rate": ins.get("u1_rate"),
                "u2_rate": ins.get("u2_rate"),
                "valid_from": ins.get("valid_from") or dt.date.today(),  # noqa: DTZ011
                "source": source[:80],
            },
        )
        count += 1
    return count


async def list_insurers(conn: AsyncConnection, query: str | None = None) -> list[dict[str, Any]]:
    await ensure_defaults(conn)
    if query and query.strip():
        like = "%" + query.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        rows = (
            await conn.execute(
                text(
                    "SELECT betriebsnummer, name, kv_additional_rate, u1_rate, u2_rate, valid_from, source, updated_at "
                    "FROM health_insurer_rates WHERE name ILIKE :q OR betriebsnummer LIKE :q ORDER BY name LIMIT 100"
                ),
                {"q": like},
            )
        ).mappings().all()
    else:
        rows = (
            await conn.execute(
                text(
                    "SELECT betriebsnummer, name, kv_additional_rate, u1_rate, u2_rate, valid_from, source, updated_at "
                    "FROM health_insurer_rates ORDER BY name LIMIT 200"
                )
            )
        ).mappings().all()
    return [dict(r) for r in rows]


async def import_bytes(
    conn: AsyncConnection,
    content: bytes,
    *,
    actor: str,
    tenant_id: UUID,
    source: str,
    source_url: str | None = None,
) -> dict[str, Any]:
    """Importiert JSON- oder ITSG-Stammdatendatei-XML-Bytes mit SHA-256-Nachweis."""
    if len(content) > MAX_FEED_BYTES:
        raise SvParameterError("Datei zu groß (max. 10 MB)")
    sha = hashlib.sha256(content).hexdigest()
    head = content[:200].lstrip()
    if head.startswith(b"<"):
        years, insurers = parse_itsg_stammdatendatei(content)
    else:
        years, insurers = parse_sv_json_feed(content)

    updated_years: list[int] = []
    for y in years:
        await save_year(
            conn, int(y["year"]), y, actor=actor, tenant_id=tenant_id, source=source,
            source_url=source_url, source_sha256=sha, verified=True,
        )
        updated_years.append(int(y["year"]))
    insurer_count = await upsert_insurers(conn, insurers, source=source)
    return {
        "years_updated": sorted(updated_years),
        "insurers_updated": insurer_count,
        "sha256": sha,
        "source": source,
    }


async def check_bmf_pap_years() -> dict[str, Any]:
    """Prüft auf bmf-steuerrechner.de, ob ein neuer amtlicher Lohnsteuer-PAP (XML) veröffentlicht wurde."""
    installed = pap_available_years()
    try:
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=False) as client:
            resp = await client.get(BMF_PAP_INDEX_URL)
        if resp.status_code >= 400:
            return {"installed": installed, "published": [], "newer_available": [], "checked": False}
        found = sorted({int(m) for m in re.findall(r"Lohnsteuer(20[2-4][0-9])\.xml", resp.text)})
        newer = [y for y in found if y > max(installed, default=0)]
        return {"installed": installed, "published": found, "newer_available": newer, "checked": True}
    except Exception:
        log.debug("BMF-PAP-Prüfung nicht erreichbar", exc_info=True)
        return {"installed": installed, "published": [], "newer_available": [], "checked": False}


async def _fetch_remote_feed(url: str) -> bytes:
    from app.services.masterdata import ConflictError

    try:
        await check_target(url)
    except (ValueError, ConflictError) as exc:
        raise SvParameterError(f"Ungültige SV-Quellen-URL: {exc}") from exc
    async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False) as client:
        resp = await client.get(url, headers={"Accept": "application/json, application/xml, text/xml"})
    if resp.status_code >= 400:
        raise SvParameterError(f"Abruf der SV-Quelle fehlgeschlagen (HTTP {resp.status_code})")
    return resp.content


async def sync_from_sources(
    conn: AsyncConnection,
    *,
    actor: str,
    tenant_id: UUID,
    custom_url: str | None = None,
) -> dict[str, Any]:
    """Synchronisiert SV-Werte & Krankenkassen aus der konfigurierten Quelle (SV_VALUES_URL) + prüft BMF-PAP."""
    await ensure_defaults(conn)
    url = (custom_url or get_settings().sv_values_url or "").strip()
    feed_result: dict[str, Any] = {"years_updated": [], "insurers_updated": 0, "source": "builtin"}
    if url:
        content = await _fetch_remote_feed(url)
        feed_result = await import_bytes(
            conn, content, actor=actor, tenant_id=tenant_id, source="remote_feed", source_url=url
        )
    pap = await check_bmf_pap_years()
    note = (
        None if url
        else (
            "Keine SV_VALUES_URL hinterlegt – BMF-PAP-Stand wurde geprüft; "
            "für automatische SV-/Kassen-Updates eine JSON- oder ITSG-XML-Quelle eintragen oder Datei hochladen."
        )
    )
    return feed_result | {"pap": pap, "url_configured": bool(url), "feed_note": note}


async def sync_from_sources_detached(
    engine: Any,
    *,
    actor: str,
    tenant_id: UUID,
    custom_url: str | None = None,
) -> dict[str, Any]:
    """Wie sync_from_sources, führt aber alle externen HTTP-Aufrufe außerhalb von DB-Transaktionen aus (B1)."""
    url = (custom_url or get_settings().sv_values_url or "").strip()
    content = await _fetch_remote_feed(url) if url else None
    pap = await check_bmf_pap_years()
    feed_result: dict[str, Any] = {"years_updated": [], "insurers_updated": 0, "source": "builtin"}
    async with engine.begin() as conn:
        await ensure_defaults(conn)
        if content is not None:
            feed_result = await import_bytes(
                conn, content, actor=actor, tenant_id=tenant_id, source="remote_feed", source_url=url
            )
    note = (
        None if url
        else (
            "Keine SV_VALUES_URL hinterlegt – BMF-PAP-Stand wurde geprüft; "
            "für automatische SV-/Kassen-Updates eine JSON- oder ITSG-XML-Quelle eintragen oder Datei hochladen."
        )
    )
    return feed_result | {"pap": pap, "url_configured": bool(url), "feed_note": note}


async def upcoming_year_status(conn: AsyncConnection, today: dt.date) -> dict[str, Any]:
    """Prüft für die Aufgabenliste, ob für das aktuelle/nächste Jahr SV-Werte vorliegen."""
    await ensure_defaults(conn)
    target = today.year + 1 if today.month >= 11 else today.year
    row = (
        await conn.execute(text("SELECT year, source, verified, fetched_at FROM sv_parameters WHERE year = :y"), {"y": target})
    ).mappings().one_or_none()
    return {"target_year": target, "present": row is not None, "verified": bool(row and row["verified"]),
            "source": row["source"] if row else None}
