"use client";

import { useEffect, useState, type FormEvent } from "react";
import { LogoUpload } from "@/components/LogoUpload";
import { Alert, Badge, Button, Card, Field, Input, PageHeader, Select } from "@/components/ui";
import { api, formatDate, HttpError, todayIso } from "@/lib/http";
import { ALL_LEGAL_FORMS, directorLabel, isCorporation, type CompanyProfile, type LegalForm } from "@/lib/types";

type Form = {
  valid_from: string;
  legal_name: string;
  legal_form: LegalForm;
  street: string;
  postal_code: string;
  city: string;
  register_court: string;
  register_number: string;
  managing_directors: string;
  tax_number: string;
  vat_id: string;
  iban: string;
  bic: string;
  bank_name: string;
  email: string;
  phone: string;
  website: string;
  small_business: boolean;
  accounting_method: "bilanz" | "euer";
  vat_cash_accounting: boolean;
};

const EMPTY: Form = {
  valid_from: todayIso(),
  legal_name: "",
  legal_form: "UG (haftungsbeschränkt)",
  street: "",
  postal_code: "",
  city: "Düsseldorf",
  register_court: "",
  register_number: "",
  managing_directors: "",
  tax_number: "",
  vat_id: "",
  iban: "",
  bic: "",
  bank_name: "",
  email: "",
  phone: "",
  website: "",
  small_business: false,
  accounting_method: "bilanz",
  vat_cash_accounting: false,
};

function fromProfile(p: CompanyProfile): Form {
  return {
    valid_from: todayIso(),
    legal_name: p.legal_name,
    legal_form: p.legal_form,
    street: p.street,
    postal_code: p.postal_code,
    city: p.city,
    register_court: p.register_court ?? "",
    register_number: p.register_number ?? "",
    managing_directors: p.managing_directors.join("\n"),
    tax_number: p.tax_number ?? "",
    vat_id: p.vat_id ?? "",
    iban: p.iban ?? "",
    bic: p.bic ?? "",
    bank_name: p.bank_name ?? "",
    email: p.email ?? "",
    phone: p.phone ?? "",
    website: p.website ?? "",
    small_business: Boolean(p.small_business),
    accounting_method: p.accounting_method ?? (isCorporation(p.legal_form) ? "bilanz" : "euer"),
    vat_cash_accounting: Boolean(p.vat_cash_accounting),
  };
}

const LEGAL_FORM_HINT: Record<LegalForm, string> = {
  "UG (haftungsbeschränkt)": "Kapitalgesellschaft · Bilanzierungspflicht · KSt + GewSt + 25 % gesetzliche Rücklage",
  GmbH: "Kapitalgesellschaft · Bilanzierungspflicht · KSt + GewSt",
  Einzelunternehmen: "Einzelunternehmer · EÜR (oder Bilanz) · ESt + GewSt (ab 24.500 € Freibetrag, § 35 EStG Anrechnung)",
  Freiberufler: "Selbstständige Arbeit (§ 18 EStG) · EÜR · ESt + Soli, keine Gewerbesteuer",
  GbR: "Gesellschaft bürgerlichen Rechts · EÜR (oder Bilanz) · GewSt (ab 24.500 € Freibetrag), Gewinnverteilung auf Gesellschafter",
};

export default function CompanyPage() {
  const [current, setCurrent] = useState<CompanyProfile | null>(null);
  const [form, setForm] = useState<Form>(EMPTY);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api<CompanyProfile | null>("GET", "/api/company-profile")
      .then((p) => {
        setCurrent(p);
        if (p) setForm(fromProfile(p));
      })
      .catch((e: unknown) => setError(e instanceof HttpError ? e.message : "Laden fehlgeschlagen"));
  }, []);

  const set = (k: keyof Form) => (e: { target: { value: string } }) => setForm((f) => ({ ...f, [k]: e.target.value }));

  function onLegalFormChange(nextForm: LegalForm) {
    setForm((f) => ({
      ...f,
      legal_form: nextForm,
      accounting_method: isCorporation(nextForm) ? "bilanz" : "euer",
    }));
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      const p = await api<CompanyProfile>("POST", "/api/company-profile", {
        ...form,
        accounting_method: isCorporation(form.legal_form) ? "bilanz" : form.accounting_method,
        vat_cash_accounting: form.small_business ? false : form.vat_cash_accounting,
        managing_directors: form.managing_directors.split("\n").map((s) => s.trim()).filter(Boolean),
      });
      setCurrent(p);
      setSaved(true);
    } catch (err) {
      setError(err instanceof HttpError ? err.message : "Speichern fehlgeschlagen");
    } finally {
      setBusy(false);
    }
  }

  const corp = isCorporation(form.legal_form);
  const dirLabel = directorLabel(form.legal_form);

  return (
    <>
      <PageHeader
        title="Firmendaten"
        description="Rechtsform, Kleinunternehmerregelung (§ 19 UStG) und Pflichtangaben für Rechnungen und Geschäftsbriefe. Jede Änderung wird als neue Version mit Gültigkeitsdatum gespeichert – bereits ausgestellte Rechnungen behalten ihre Angaben."
      />
      {current && (
        <div className="mb-4 space-y-2">
          {current.missing_for_invoices.length > 0 ? (
            <Alert kind="warning">Für Rechnungen fehlt noch: {current.missing_for_invoices.join(", ")}.</Alert>
          ) : (
            <Alert kind="success">
              Alle Pflichtangaben für Rechnungen sind vorhanden (gültig ab {formatDate(current.valid_from)} · {current.legal_form}
              {current.small_business ? " · Kleinunternehmer § 19 UStG" : ""} · {current.accounting_method === "euer" ? "EÜR" : "Bilanz"}).
            </Alert>
          )}
        </div>
      )}
      <LogoUpload />
      <Card>
        <form onSubmit={submit} className="grid gap-4 md:grid-cols-2">
          <Field label="Gültig ab" hint="Neue Version gilt ab diesem Datum (z. B. 01.01. bei Wechsel Regelbesteuerung/Kleinunternehmer)">
            <Input type="date" required value={form.valid_from} onChange={set("valid_from")} />
          </Field>
          <Field label="Rechtsform" hint={LEGAL_FORM_HINT[form.legal_form]}>
            <Select value={form.legal_form} onChange={(e) => onLegalFormChange(e.target.value as LegalForm)}>
              {ALL_LEGAL_FORMS.map((lf) => (
                <option key={lf} value={lf}>{lf}</option>
              ))}
            </Select>
          </Field>
          <Field
            label={corp ? "Firmenname inkl. Rechtsform" : "Firmenname / Name des Unternehmens"}
            className="md:col-span-2"
            hint={
              corp
                ? `Muss den Zusatz „${form.legal_form}“ enthalten`
                : form.legal_form === "GbR"
                  ? "z. B. „Muster & Partner GbR“"
                  : "z. B. „Max Mustermann“ oder „Max Mustermann – Beratung“"
            }
          >
            <Input required value={form.legal_name} onChange={set("legal_name")} />
          </Field>

          <div className="rounded-lg border border-slate-200 bg-slate-50/70 p-4 md:col-span-2 dark:border-slate-800 dark:bg-slate-900/40">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-medium">Umsatzsteuer & Gewinnermittlung</h2>
              <div className="flex flex-wrap gap-1.5">
                {form.small_business && <Badge tone="amber">Kleinunternehmer § 19 UStG</Badge>}
                <Badge tone="blue">{corp || form.accounting_method === "bilanz" ? "Bilanz" : "EÜR (§ 4 Abs. 3 EStG)"}</Badge>
              </div>
            </div>
            <div className="grid gap-4 md:grid-cols-2">
              <div className="md:col-span-2">
                <label className="flex items-start gap-2.5 text-sm">
                  <input
                    type="checkbox"
                    className="mt-0.5"
                    checked={form.small_business}
                    onChange={(e) => setForm((f) => ({ ...f, small_business: e.target.checked, vat_cash_accounting: e.target.checked ? false : f.vat_cash_accounting }))}
                  />
                  <span>
                    <strong className="font-medium">Kleinunternehmerregelung nach § 19 UStG anwenden</strong>
                    <span className="mt-0.5 block text-xs text-slate-500">
                      Vorjahresumsatz ≤ 25.000 € und laufendes Jahr ≤ 100.000 €. Greift automatisch überall: Rechnungen, Angebote & Verträge werden ohne Umsatzsteuer (0 %) mit Pflichthinweis erstellt, bei Eingangsbelegen entfällt der Vorsteuerabzug (Brutto = Betriebsausgabe), und die Umsatzgrenzen werden überwacht.
                    </span>
                  </span>
                </label>
              </div>
              <Field
                label="Gewinnermittlungsart"
                hint={corp ? "Für Kapitalgesellschaften gesetzlich vorgeschrieben" : "Für Einzelunternehmen, Freiberufler und GbR ist die EÜR Standard"}
              >
                <Select
                  value={corp ? "bilanz" : form.accounting_method}
                  disabled={corp}
                  onChange={(e) => setForm((f) => ({ ...f, accounting_method: e.target.value as "bilanz" | "euer" }))}
                >
                  <option value="euer">EÜR – Einnahmen-Überschuss-Rechnung (§ 4 Abs. 3 EStG)</option>
                  <option value="bilanz">Bilanz – doppelte Buchführung (§ 4 Abs. 1 EStG / HGB)</option>
                </Select>
              </Field>
              <div className="flex items-center">
                <label className={`flex items-start gap-2.5 text-sm ${form.small_business ? "opacity-50" : ""}`}>
                  <input
                    type="checkbox"
                    className="mt-0.5"
                    disabled={form.small_business}
                    checked={!form.small_business && form.vat_cash_accounting}
                    onChange={(e) => setForm((f) => ({ ...f, vat_cash_accounting: e.target.checked }))}
                  />
                  <span>
                    <span className="font-medium">Ist-Versteuerung (§ 20 UStG)</span>
                    <span className="block text-xs text-slate-500">Umsatzsteuer entsteht erst bei Zahlungseingang (Antrag beim Finanzamt erforderlich).</span>
                  </span>
                </label>
              </div>
            </div>
          </div>

          <Field label="Straße und Hausnummer">
            <Input required value={form.street} onChange={set("street")} />
          </Field>
          <div className="grid grid-cols-3 gap-2">
            <Field label="PLZ">
              <Input required inputMode="numeric" pattern="[0-9]{5}" value={form.postal_code} onChange={set("postal_code")} />
            </Field>
            <Field label="Ort" className="col-span-2">
              <Input required value={form.city} onChange={set("city")} />
            </Field>
          </div>
          <Field label={corp ? "Registergericht" : "Registergericht (optional)"} hint={corp ? "Pflichtangabe (§ 35a GmbHG)" : "Nur falls im Handels- oder Gesellschaftsregister eingetragen (z. B. e. K. / eGbR)"}>
            <Input value={form.register_court} onChange={set("register_court")} />
          </Field>
          <Field label={corp ? "Handelsregisternummer" : "Registernummer (optional)"} hint={corp ? "z. B. HRB 12345" : "z. B. HRA 12345 oder GsR 123"}>
            <Input value={form.register_number} onChange={set("register_number")} />
          </Field>
          <Field
            label={dirLabel}
            hint={
              form.legal_form === "GbR"
                ? "Ein Name pro Zeile – alle Gesellschafter der GbR"
                : corp
                  ? "Ein Name pro Zeile – alle Geschäftsführer"
                  : "Vor- und Nachname des Inhabers / der Inhaberin"
            }
            className="md:col-span-2"
          >
            <textarea
              rows={corp || form.legal_form === "GbR" ? 3 : 2}
              required
              value={form.managing_directors}
              onChange={set("managing_directors")}
              className="w-full rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-sm dark:border-slate-700 dark:bg-slate-950"
            />
          </Field>
          <Field label="Steuernummer">
            <Input value={form.tax_number} onChange={set("tax_number")} />
          </Field>
          <Field label="USt-IdNr" hint={form.small_business ? "Optional (z. B. für EU-Reverse-Charge-Einkäufe)" : "Format DE123456789"}>
            <Input value={form.vat_id} onChange={set("vat_id")} />
          </Field>
          <Field label="IBAN">
            <Input value={form.iban} onChange={set("iban")} />
          </Field>
          <div className="grid grid-cols-2 gap-2">
            <Field label="BIC">
              <Input value={form.bic} onChange={set("bic")} />
            </Field>
            <Field label="Bank">
              <Input value={form.bank_name} onChange={set("bank_name")} />
            </Field>
          </div>
          <Field label="E-Mail">
            <Input type="email" value={form.email} onChange={set("email")} />
          </Field>
          <Field label="Telefon">
            <Input value={form.phone} onChange={set("phone")} />
          </Field>
          <Field label="Website" className="md:col-span-2">
            <Input value={form.website} onChange={set("website")} />
          </Field>
          <div className="space-y-3 md:col-span-2">
            {error && <Alert>{error}</Alert>}
            {saved && <Alert kind="success">Neue Version gespeichert.</Alert>}
            <Button type="submit" variant="primary" disabled={busy}>
              {busy ? "Speichere …" : "Als neue Version speichern"}
            </Button>
          </div>
        </form>
      </Card>
    </>
  );
}
