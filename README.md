<div align="center">

<img src="docs/bilder/logo.svg" alt="OpenEmployed Logo" width="112" height="112">

# OpenEmployed

### Deine ganze Firma. Auf deinem Server. Ohne Abo.

Rechnungen, Buchhaltung, **Lohn**, Personal, **Terminkalender**, **Niederlassungen**, Verträge und Steuern für
**Einzelunternehmen (inkl. Kleinunternehmer § 19 UStG), Freiberufler, GbR, UG und GmbH** –
selbst gehostet, GoBD-konform und offen bis zur letzten Zeile.

[![Lizenz: AGPL-3.0](https://img.shields.io/badge/Lizenz-AGPL--3.0-0d6662?style=for-the-badge)](LICENSE)
[![Version](https://img.shields.io/badge/Version-0.9.0-2bbcac?style=for-the-badge)](VERSION)
[![Self-Hosted](https://img.shields.io/badge/Self--Hosted-Docker-2496ED?style=for-the-badge&logo=docker&logoColor=white)](#schnellstart)

[**Schnellstart**](#schnellstart) · [Funktionen](#was-openemployed-kann) · [Lokal ausprobieren](docs/lokal-testen.md) ·
[Betrieb](docs/betrieb.md) · [GoBD-Verfahrensdokumentation](docs/verfahrensdokumentation.md)

</div>

<br>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/bilder/dashboard-dark.png">
  <img alt="OpenEmployed – Übersicht mit frei verfügbarem Kapital, Einrichtung und Aufgaben (Demodaten)" src="docs/bilder/dashboard-light.png">
</picture>

<p align="center"><sub>Die Übersicht zeigt, was <b>wirklich</b> frei verfügbar ist – nach Umsatzsteuer, Ertragsteuer-Rücklage und offenen Rechnungen. (Demodaten)</sub></p>

## Warum OpenEmployed?

> Buchhaltungs-Abo, Lohnbüro, Signatur-Dienst, Zeiterfassung – und die Daten liegen überall verteilt.
> OpenEmployed ist **ein** System, in dem jeder Euro genau einmal erfasst wird: vom Angebot über Rechnung und Zahlungseingang
> bis zur Umsatzsteuer-Voranmeldung, zur Gehaltsabrechnung und zum DATEV-Export.

<table>
<tr>
<td width="33%" valign="top">

**🔒 Deine Daten bleiben bei dir**<br>
Läuft komplett auf deinem Server – ohne Zwangs-Cloud und ohne schweres Ollama. Feste **MCP-Module** schaltest du gezielt
ein, wenn du externe KI-Clients verbinden willst.

</td>
<td width="33%" valign="top">

**🧾 Lohn & SV immer aktuell**<br>
Lohnsteuer nach amtlichem BMF-Programmablaufplan – inklusive Midijob, Dienstwagen und Pfändung. **Sozialversicherungswerte &
Krankenkassen-Zusatzbeiträge** werden automatisch per JSON-Feed oder ITSG-Stammdatendatei (XML, § 98a SGB IV) aktualisiert –
ohne Software-Update.

</td>
<td width="33%" valign="top">

**🏢 Alle Rechtsformen & Standorte**<br>
**Einzelunternehmen**, **Freiberufler**, **GbR**, **UG** und **GmbH** inkl. **Kleinunternehmerregelung (§ 19 UStG)**, **EÜR**
(§ 4 Abs. 3 EStG), **Ist-Versteuerung** (§ 20 UStG) sowie **mehrere Niederlassungen** unter einer Firma mit Standort-BWA.

</td>
</tr>
<tr>
<td valign="top">

**📜 GoBD von Anfang an**<br>
Unveränderbares Journal mit Hash-Kette, Audit-Protokoll, Aufbewahrungsfristen und Spiegelung auf S3 mit Object Lock.

</td>
<td valign="top">

**🏦 Subsembly FINTS/Connect & Open Banking**<br>
**Subsembly FINTS/Connect** (Token angeben &amp; loslegen – N26, Revolut, Qonto, PayPal, ING, DKB, Sparkassen &amp; Volksbanken,
nur 1× alle 180 Tage SCA), optional **Open Banking / PSD2** (Enable Banking &amp; GoCardless), **Wise API** sowie CAMT/MT940/CSV.

</td>
<td valign="top">

**🇩🇪 Gemacht für Deutschland**<br>
XRechnung 3.0, ZUGFeRD (EN 16931 XSD + Schematron geprüft, auch für § 19 UStG), Peppol, ELSTER (Hersteller-ID live
einstellbar), SEPA, DATEV, SKR03/04, Feiertage aller Bundesländer – komplett auf Deutsch.

</td>
</tr>
</table>

## Was OpenEmployed kann

| Bereich | Funktionen |
|---|---|
| **Rechtsformen & § 19 UStG** | **Einzelunternehmen**, **Freiberufler** (ohne Gewerbesteuer), **GbR**, **UG (haftungsbeschränkt)** und **GmbH**; durchgängige **Kleinunternehmerregelung (§ 19 UStG)** mit Umsatzgrenzen-Monitor (25.000 € / 100.000 € ab 2025), automatischem Hinweistext, 0-%-E-Rechnung (EN 16931 Kategorie `E`), Vorsteuer-Sperre und korrekter §-13b-Reverse-Charge-Behandlung; **EÜR** (§ 4 Abs. 3 EStG) und **Ist-Versteuerung** (§ 20 UStG) |
| **Terminkalender** | Monats-, Wochen- und Listenansicht (`/kalender`), Kunden- und Niederlassungszuordnung, direkte Verknüpfung von **Dienstleistungen & Produkten** (mit automatischer B2B/B2C- & Kleinunternehmer-Steuerlogik), Konfliktprüfung, `.ics`-Kalenderexport sowie **1-Klick-Rechnung** und **Sammelrechnung** direkt aus Terminen |
| **Niederlassungen** | Mehrere Filialen/Standorte unter einer Firma (`/niederlassungen`) mit Kostenstelle, Standortleiter und Adresse; Zuordnung in Rechnungen, Angeboten, Belegen, Verträgen, Projekten, Mitarbeitern und Terminen; **Standort-Controlling**, Vergleichs-Charts, **Standort-BWA** (inkl. aufgeteilter Lohnbuchungen) und Journal-/SuSa-Filter pro Niederlassung |
| **Vertrieb** | Pipeline (Leads → Angebot → Vertrag), Angebote mit Online-Annahme, Verträge mit Abo-Abrechnung, Kundenportal |
| **Rechnungen** | E-Rechnung ZUGFeRD/Factur-X und **XRechnung 3.0** (Leitweg-ID, auch für Kleinunternehmer ohne USt-IdNr./HRB), Versand per E-Mail oder **Peppol**, Auslandskunden (EU-Reverse-Charge, Drittland), **Fremdwährungen** mit EZB-Kurs, Mahnwesen |
| **Belege** | Belegpostfach (IMAP), Handy-Erfassung, deterministisches E-Rechnungs-Auslesen (ZUGFeRD/XRechnung), Lieferanten-Regeln, automatische Bewirtungs- (70/30) und §-13b-Logik |
| **Buchhaltung & Banking** | Doppelte Buchführung SKR03/SKR04 mit Standort-Filter, **Subsembly FINTS/Connect** (Token aus `subsembly.com/shop` angeben &amp; loslegen – N26, Revolut, Qonto, PayPal, ING, DKB, Sparkassen u. v. m.), optional **Open Banking / PSD2** (Enable Banking &amp; GoCardless) &amp; **Wise Business API**, Bankimport (CAMT.053, MT940, CSV inkl. N26-Format), automatische Zahlungszuordnung, Anlagen &amp; AfA, Eröffnungsbilanz, DATEV-Export (inkl. EU/Drittland &amp; § 19 UStG), Monats- &amp; Jahresabschluss |
| **KI & feste MCP-Module** | **Kein Ollama erforderlich:** 6 feste, kuratierte **MCP-Module** (`POST /api/mcp`, JSON-RPC 2.0) einzeln im laufenden Betrieb zuschaltbar (Rechnungen/Kalender, Belege, Buchhaltung/BWA, Steuern/UStVA, Lohn/Personal, Handbuch/Archiv) + optionales Entwurfs-Schreibrecht (Rechnungs- & Beleg-Entwürfe, Kunden/Kontakte, Produkte/Dienstleistungen, Lieferanten, Termine, Bank-Zuordnung; Buchen & Freigabe nur in der App); **Claude-Anbindung per OAuth-Anmeldung** (Connector `…/api/mcp`); geschützt durch API-Schlüssel &amp; Rollenrechte, GoBD-Festschreibung bleibt technisch gesperrt |
| **Zahlungsverkehr** | SEPA-Überweisungen (pain.001) und -Lastschriften mit Mandaten (pain.008) |
| **Lohn & automatische SV-Werte** | Lohnsteuer exakt nach amtlichem BMF-Programmablaufplan (gegen BMF-Rechner geprüft), Midijob/Übergangsbereich, Minijob, Sonderzahlungen, Sachbezüge &amp; Dienstwagen, Pfändung (§ 850c ZPO), DEÜV-Meldungen, Beitragsnachweise, Lohnsteuerbescheinigung, Lohnbuchung je Niederlassung, **Mitarbeiter-Portal**; **automatischer Bezug aktueller Sozialversicherungswerte &amp; Krankenkassen-Zusatzbeiträge** (JSON-Feed oder amtliche ITSG/GKV-AG Stammdatendatei XML nach § 98a SGB IV) inkl. wöchentlichem Job, Plausibilitätsprüfung &amp; BMF-PAP-Check |
| **Personal** | Stempeluhr, Urlaub und Abwesenheiten, Feiertage aller Bundesländer im Kalender, Überstunden und Zeitkonto, On-/Offboarding-Checklisten, digitale Personalakte mit Vertragsvorlagen |
| **Signaturen** | Verträge über **Documenso** (automatisch verbunden), Prüfung der Formvorschriften (Textform/Schriftform), optional qualifizierte elektronische Signatur über externen Anbieter, sonst Ausdruck oder E-Mail mit Scan-Rücklauf |
| **Steuern** | UStVA (Soll- oder **Ist-Versteuerung nach § 20 UStG** inkl. anteiliger Teilzahlungen) mit ELSTER-Versand (ERiC, Hersteller-ID direkt im laufenden Betrieb einstellbar), ZM, Dauerfristverlängerung, rechtsformabhängige Ertragsteuerschätzung (KSt/GewSt für UG/GmbH, ESt nach § 32a + § 35 GewSt-Anrechnung für Einzelunternehmen/GbR, GewSt-Befreiung für Freiberufler, EÜR-Basis), BWA gesamt &amp; pro Niederlassung |
| **Archiv** | Revisionssicher: Hash-Kette, Aufbewahrungsfristen, Volltextsuche, gesendete E-Mails als .eml, Spiegelung auf S3 (Object Lock) / WebDAV / Festplatte, GoBD-Export (Z3) mit Prüfskript |
| **Team** | Projekte (Kanban), Zeiterfassung mit Abrechnung, Reisekosten |
| **Automatisierung** | Eingebaute Jobs (inkl. Bank-Abruf, SV-Werte-Sync &amp; **täglichem automatischen GitHub-Update**) plus eigene **Workflows** (Cron/Ereignis, Blöcke mit Wenn/Sonst, E-Mail, Aufgabe, HTTP, Python in Sandbox), REST-API-Schlüssel, signierte Webhooks |
| **Verwaltung & Selbst-Update** | Mehrere Firmen &amp; Niederlassungen, Rollenrechte, SSO/OIDC &amp; 2FA, alle wichtigen IDs (`FinTS-Produkt-ID`, `ELSTER-Hersteller-ID`, `Subsembly Token`, `MCP-Module`) **sofort im laufenden Betrieb in der App konfigurierbar**, **1-Klick- &amp; tägliche automatische Updates direkt von GitHub** (Sicherung → Pull → Neubau → Migrationen) unter *System &amp; Integrationen → Version &amp; Sicherung* |

## Schnellstart

Voraussetzungen: Docker mit Compose, `make`, `openssl`, `python3`.

```bash
make install-lokal   # zum Ausprobieren: Testpostfach, Entwickler-Anmeldung, Demodaten mit „make demo“
```

```bash
make install         # Server hinter nginx (Ports nur auf 127.0.0.1), danach /einrichtung im Browser
```

| Adresse (lokal) | Dienst |
|---|---|
| http://localhost | OpenEmployed |
| http://localhost:8025 | Testpostfach (Mailpit) – nichts verlässt den Rechner |
| http://localhost/api/docs | API-Dokumentation (nicht in Produktion) |
| http://sign.localhost | Documenso (digitale Signatur) |

Updates: `make update` (Sicherung → neuer Stand → Neubau → Migrationen). Sicherung sofort: `make backup`.

## Einrichtung

Nach dem ersten Start führt der Assistent unter **/einrichtung** durch Firma, Steuern, E-Mail, Anmeldung und Team. Alles lässt sich
später unter *System & Integrationen* ändern – ohne `.env`-Bearbeitung (Geheimnisse liegen verschlüsselt in der Datenbank).

- **E-Mail:** Microsoft 365 (OAuth), Google Workspace, IONOS, STRATO, netcup, Hetzner, mailbox.org, Posteo, GMX, WEB.DE, Telekom, iCloud,
  Fastmail, Zoho oder eigener Server – Details in [docs/betrieb.md](docs/betrieb.md#4a-e-mail-anbieter).
- **Anmeldung:** Google, Microsoft Entra ID, beliebiger OIDC-Anbieter (Keycloak, Authentik …) oder E-Mail + Passwort mit TOTP.
- **ELSTER, KI, Peppol:** siehe [docs/betrieb.md](docs/betrieb.md).

## Architektur

| Dienst | Technik |
|---|---|
| `frontend` | Next.js 16, Tailwind 4 |
| `backend` | FastAPI, SQLAlchemy (async), Alembic |
| `ledger` | Rust (axum) – Festschreibung mit Hash-Kette und lückenlosen Nummernkreisen (GoBD) |
| `postgres` | PostgreSQL 17 |
| `sandbox` | isolierte Ausführung von Python-Schritten in Workflows |
| `documenso` | digitale Signatur (selbst gehostet) |
| `backup` | tägliche, geprüfte Datensicherung |
| `updater` | isolierter GitHub-Selbst-Updater (täglich automatisch & 1-Klick in der App) |

<a id="entwicklung"></a>Tests: `make test` · Typprüfung und Linter: `make lint`.


## Mitmachen

Fehler und Ideen gern als [Issue](../../issues) melden, Änderungen als Pull Request. Vor einem Pull Request bitte die Tests
ausführen (`make test`) und `make lint`. Sicherheitslücken bitte **nicht** öffentlich melden – siehe [SECURITY.md](SECURITY.md).

## Haftungsausschluss

OpenEmployed ersetzt keine Steuer- oder Rechtsberatung. Steuer-, Lohn- und Sozialversicherungswerte werden sorgfältig gepflegt
und gegen amtliche Prüfdaten getestet, dennoch ohne Gewähr. Abschlüsse und Meldungen bitte mit eurer Steuerberatung abstimmen;
vor dem Produktivstart einen Monat parallel mit dem bisherigen Lohnbüro abrechnen.

## Lizenz

[GNU Affero General Public License v3.0](LICENSE) – frei nutzbar, veränderbar und weitergebbar. Wer eine veränderte Fassung
als Dienst für andere betreibt, muss den Quellcode dieser Fassung ebenfalls offenlegen.
