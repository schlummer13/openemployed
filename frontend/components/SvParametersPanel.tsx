"use client";

import Link from "next/link";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useUser } from "@/components/AuthGate";
import { useFeedback } from "@/components/Feedback";
import { Alert, Badge, Button, Card, CardHeader, Drawer, Field, Input, PageSkeleton, Stat, Table } from "@/components/ui";
import { formatEuro, toApiDecimal } from "@/lib/api";
import { api, formatDate, HttpError, upload } from "@/lib/http";

export interface SvYearRow {
  year: number;
  bbg_rv_month: string;
  bbg_kv_month: string;
  rv_rate: string;
  av_rate: string;
  kv_rate: string;
  kv_additional_rate: string;
  pv_rate: string;
  pv_childless_surcharge: string;
  pv_child_reduction: string;
  pv_saxony_extra_employee: string;
  u1_rate: string;
  u2_rate: string;
  insolvency_levy: string;
  minijob_limit: string;
  midijob_upper: string;
  midijob_factor: string;
  minimum_wage: string;
  basic_allowance: string;
  solz_threshold_single: string;
  source: string;
  source_url: string | null;
  source_sha256: string | null;
  fetched_at: string | null;
  verified: boolean;
  updated_by: string;
  updated_at: string;
}

interface SvPayload {
  years: SvYearRow[];
  current_year: number;
  upcoming: { target_year: number; present: boolean; verified: boolean; source: string | null };
  sv_values_url: string;
  pap_years: number[];
  insurers_count: number;
}

export interface InsurerRate {
  betriebsnummer: string;
  name: string;
  kv_additional_rate: string;
  u1_rate: string | null;
  u2_rate: string | null;
  valid_from: string;
  source: string;
}

const pct = (v: string) => `${v.replace(/\.?0+$/, "").replace(".", ",")} %`;
const de = (v: string) => v.replace(".", ",");

export function SvParametersPanel({ onUpdated }: { onUpdated?: () => void }) {
  const me = useUser();
  const canWrite = me?.permissions?.admin === "write";
  const { toast } = useFeedback();
  const [data, setData] = useState<SvPayload | null>(null);
  const [insurers, setInsurers] = useState<InsurerRate[]>([]);
  const [q, setQ] = useState("");
  const [syncUrl, setSyncUrl] = useState("");
  const [papNotice, setPapNotice] = useState<number[] | null>(null);
  const [feedNote, setFeedNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [edit, setEdit] = useState<SvYearRow | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    setError(null);
    void Promise.all([
      api<SvPayload>("GET", "/api/payroll/sv-parameters"),
      api<{ insurers: InsurerRate[] }>("GET", "/api/payroll/insurers"),
    ])
      .then(([sv, ins]) => {
        setData(sv);
        setSyncUrl((prev) => prev || sv.sv_values_url || "");
        setInsurers(ins.insurers);
      })
      .catch((e) => setError(e instanceof HttpError ? e.message : "SV-Werte konnten nicht geladen werden"));
  }, []);

  useEffect(load, [load]);

  const runSync = async () => {
    setBusy(true);
    setError(null);
    try {
      const res = await api<{
        years_updated: number[];
        insurers_updated: number;
        url_configured: boolean;
        feed_note?: string | null;
        pap: { installed: number[]; published: number[]; newer_available: number[]; checked: boolean };
      }>("POST", "/api/payroll/sv-parameters/sync", { url: syncUrl.trim() || null });
      const parts: string[] = [];
      if (res.years_updated.length) parts.push(`Jahre ${res.years_updated.join(", ")} aktualisiert`);
      if (res.insurers_updated) parts.push(`${res.insurers_updated} Krankenkassen aktualisiert`);
      if (res.pap.newer_available.length) setPapNotice(res.pap.newer_available);
      setFeedNote(res.feed_note ?? null);
      toast(
        parts.length
          ? parts.join(" · ")
          : res.url_configured
            ? "Prüfung abgeschlossen – SV-Werte sind aktuell."
            : "BMF-PAP geprüft. Keine SV-Feed-URL hinterlegt – bitte URL eintragen oder ITSG-XML/JSON hochladen.",
        res.url_configured || parts.length ? "success" : "info",
      );
      load();
      onUpdated?.();
    } catch (e) {
      setError(e instanceof HttpError ? e.message : "Abruf fehlgeschlagen");
    } finally {
      setBusy(false);
    }
  };

  const uploadFile = async (file: File) => {
    setBusy(true);
    setError(null);
    try {
      const res = await upload<{ years_updated: number[]; insurers_updated: number }>("/api/payroll/sv-parameters/upload-xml", file);
      toast(`Import erfolgreich: ${res.years_updated.length} Jahr(e), ${res.insurers_updated} Krankenkasse(n) aktualisiert.`);
      load();
      onUpdated?.();
    } catch (e) {
      setError(e instanceof HttpError ? e.message : "Datei-Import fehlgeschlagen");
    } finally {
      setBusy(false);
    }
  };

  const saveEdit = async (e: FormEvent) => {
    e.preventDefault();
    if (!edit) return;
    setBusy(true);
    setError(null);
    try {
      await api("PUT", `/api/payroll/sv-parameters/${edit.year}`, {
        bbg_rv_month: toApiDecimal(edit.bbg_rv_month),
        bbg_kv_month: toApiDecimal(edit.bbg_kv_month),
        rv_rate: toApiDecimal(edit.rv_rate),
        av_rate: toApiDecimal(edit.av_rate),
        kv_rate: toApiDecimal(edit.kv_rate),
        kv_additional_rate: toApiDecimal(edit.kv_additional_rate),
        pv_rate: toApiDecimal(edit.pv_rate),
        pv_childless_surcharge: toApiDecimal(edit.pv_childless_surcharge),
        pv_child_reduction: toApiDecimal(edit.pv_child_reduction),
        pv_saxony_extra_employee: toApiDecimal(edit.pv_saxony_extra_employee),
        u1_rate: toApiDecimal(edit.u1_rate),
        u2_rate: toApiDecimal(edit.u2_rate),
        insolvency_levy: toApiDecimal(edit.insolvency_levy),
        minijob_limit: toApiDecimal(edit.minijob_limit),
        midijob_upper: toApiDecimal(edit.midijob_upper),
        minimum_wage: toApiDecimal(edit.minimum_wage),
        basic_allowance: toApiDecimal(edit.basic_allowance),
        solz_threshold_single: toApiDecimal(edit.solz_threshold_single),
      });
      toast(`SV-Werte für ${edit.year} gespeichert.`);
      setEdit(null);
      load();
      onUpdated?.();
    } catch (err) {
      setError(err instanceof HttpError ? err.message : "Speichern fehlgeschlagen");
    } finally {
      setBusy(false);
    }
  };

  if (error && !data) return <Alert>{error}</Alert>;
  if (!data) return <PageSkeleton stats={3} rows={4} />;

  const active = data.years.find((y) => y.year === data.current_year) ?? data.years[0];
  const filteredInsurers = q.trim()
    ? insurers.filter((i) => i.name.toLowerCase().includes(q.trim().toLowerCase()) || i.betriebsnummer.includes(q.trim()))
    : insurers;

  return (
    <div className="grid gap-6">
      {error && <Alert>{error}</Alert>}
      {papNotice && papNotice.length > 0 && (
        <Alert kind="info">
          Das Bundesfinanzministerium (BMF) hat neue Lohnsteuer-Programmablaufpläne veröffentlicht: <strong>{papNotice.join(", ")}</strong>. Die SV-Rechengrößen laufen unabhängig davon automatisch weiter.
        </Alert>
      )}
      {feedNote && <Alert kind="info">{feedNote}</Alert>}

      {active && (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <Stat label={`BBG RV / AV (${active.year})`} value={formatEuro(active.bbg_rv_month)} hint={`RV ${pct(active.rv_rate)} · AV ${pct(active.av_rate)}`} />
          <Stat label={`BBG KV / PV (${active.year})`} value={formatEuro(active.bbg_kv_month)} hint={`KV ${pct(active.kv_rate)} + Ø ${pct(active.kv_additional_rate)} · PV ${pct(active.pv_rate)}`} />
          <Stat label={`Mindestlohn & Minijob (${active.year})`} value={`${formatEuro(active.minimum_wage)}/Std.`} hint={`Minijob ${formatEuro(active.minijob_limit)} · Midijob bis ${formatEuro(active.midijob_upper)}`} />
          <Stat label="Krankenkassen-Sätze" value={String(data.insurers_count)} hint={`BMF-PAP aktiv: ${data.pap_years.join(", ")}`} />
        </div>
      )}

      {canWrite && (
        <Card>
          <CardHeader
            title="Automatischer Bezug & Import (ohne Software-Update)"
            description="SV-Rechengrößen und Krankenkassen-Zusatzbeiträge werden aus der Datenbank geladen und wöchentlich über die konfigurierte Quelle (JSON-Feed oder amtliche ITSG/GKV-AG Stammdatendatei XML nach § 98a SGB IV) aktualisiert."
          />
          <div className="grid gap-3 sm:grid-cols-[1fr_auto_auto]">
            <Input
              aria-label="SV-Quelle URL"
              placeholder="HTTPS-URL zu JSON-Feed oder ITSG Stammdatendatei XML (optional)"
              value={syncUrl}
              onChange={(e) => setSyncUrl(e.target.value)}
            />
            <Button variant="primary" disabled={busy} onClick={() => void runSync()}>
              {busy ? "Prüfe …" : "Jetzt aktualisieren"}
            </Button>
            <label className="cursor-pointer inline-flex h-9 items-center justify-center rounded-lg border border-slate-300 bg-white px-3.5 text-sm font-medium text-slate-700 shadow-sm hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200 dark:hover:bg-slate-800">
              ITSG-XML / JSON hochladen
              <input
                type="file"
                accept=".xml,.json,application/xml,text/xml,application/json"
                className="sr-only"
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) void uploadFile(f);
                  e.target.value = "";
                }}
              />
            </label>
          </div>
          <p className="mt-2 text-xs text-slate-500">
            Dauerhafte Feed-URL unter <Link href="/einstellungen/system" className="text-brand-700 underline dark:text-brand-300">System &amp; Integrationen → Lohn &amp; SV-Werte</Link> hinterlegen. Der automatische Job „Sozialversicherungswerte aktualisieren“ läuft jeden Montag und prüft alle Werte gegen strenge Plausibilitätsgrenzen (inkl. SHA-256-Protokoll).
          </p>
        </Card>
      )}

      <Card>
        <CardHeader title="Hinterlegte Jahreswerte" description="Für jeden Lohnlauf werden automatisch die Werte des jeweiligen Abrechnungsjahres verwendet." />
        <Table head={<tr><th>Jahr</th><th className="text-right">BBG RV</th><th className="text-right">BBG KV</th><th className="text-right">RV / AV</th><th className="text-right">KV + Ø ZB</th><th className="text-right">PV</th><th className="text-right">Mindestlohn</th><th className="text-right">Minijob</th><th>Quelle</th><th /></tr>}>
          {data.years.map((y) => (
            <tr key={y.year}>
              <td className="px-4 py-2.5 font-semibold tabular">
                {y.year} {y.year === data.current_year && <Badge tone="blue">aktiv</Badge>}
              </td>
              <td className="px-4 py-2.5 text-right tabular">{formatEuro(y.bbg_rv_month)}</td>
              <td className="px-4 py-2.5 text-right tabular">{formatEuro(y.bbg_kv_month)}</td>
              <td className="px-4 py-2.5 text-right tabular">{pct(y.rv_rate)} / {pct(y.av_rate)}</td>
              <td className="px-4 py-2.5 text-right tabular">{pct(y.kv_rate)} + {pct(y.kv_additional_rate)}</td>
              <td className="px-4 py-2.5 text-right tabular">{pct(y.pv_rate)}</td>
              <td className="px-4 py-2.5 text-right tabular">{formatEuro(y.minimum_wage)}</td>
              <td className="px-4 py-2.5 text-right tabular">{formatEuro(y.minijob_limit)}</td>
              <td className="px-4 py-2.5 text-xs text-slate-500">
                <Badge tone={y.source === "remote_feed" || y.source === "upload" ? "green" : "slate"}>{y.source}</Badge>
                {y.fetched_at && <span className="block">{formatDate(y.fetched_at)}</span>}
              </td>
              <td className="px-4 py-2.5 text-right">
                {canWrite && (
                  <Button className="!px-2.5 !h-7 !py-0 !text-xs" onClick={() => setEdit({
                    ...y,
                    bbg_rv_month: de(y.bbg_rv_month), bbg_kv_month: de(y.bbg_kv_month),
                    rv_rate: de(y.rv_rate), av_rate: de(y.av_rate), kv_rate: de(y.kv_rate),
                    kv_additional_rate: de(y.kv_additional_rate), pv_rate: de(y.pv_rate),
                    pv_childless_surcharge: de(y.pv_childless_surcharge), pv_child_reduction: de(y.pv_child_reduction),
                    pv_saxony_extra_employee: de(y.pv_saxony_extra_employee), u1_rate: de(y.u1_rate),
                    u2_rate: de(y.u2_rate), insolvency_levy: de(y.insolvency_levy),
                    minijob_limit: de(y.minijob_limit), midijob_upper: de(y.midijob_upper),
                    minimum_wage: de(y.minimum_wage), basic_allowance: de(y.basic_allowance),
                    solz_threshold_single: de(y.solz_threshold_single),
                  })}>Bearbeiten</Button>
                )}
              </td>
            </tr>
          ))}
        </Table>
      </Card>

      <Card>
        <CardHeader
          title="Krankenkassen & Zusatzbeiträge"
          description="Wird beim Anlegen/Bearbeiten von Mitarbeitern als Schnellauswahl angeboten und über die ITSG-Stammdatendatei XML automatisch aktualisiert."
          actions={<Input aria-label="Krankenkasse suchen" placeholder="Krankenkasse oder Betriebsnummer …" value={q} onChange={(e) => setQ(e.target.value)} className="!w-64" />}
        />
        <Table head={<tr><th>Betriebsnummer</th><th>Krankenkasse</th><th className="text-right">Zusatzbeitrag</th><th className="text-right">U1 / U2</th><th>Quelle</th></tr>}>
          {filteredInsurers.slice(0, 40).map((ins) => (
            <tr key={ins.betriebsnummer}>
              <td className="px-4 py-2 font-mono text-xs text-slate-500">{ins.betriebsnummer}</td>
              <td className="px-4 py-2 font-medium">{ins.name}</td>
              <td className="px-4 py-2 text-right font-medium tabular">{pct(ins.kv_additional_rate)}</td>
              <td className="px-4 py-2 text-right text-xs tabular text-slate-500">
                {ins.u1_rate ? pct(ins.u1_rate) : "–"} / {ins.u2_rate ? pct(ins.u2_rate) : "–"}
              </td>
              <td className="px-4 py-2 text-xs text-slate-500">{ins.source}</td>
            </tr>
          ))}
        </Table>
      </Card>

      <Drawer open={!!edit} onClose={() => setEdit(null)} size="lg" title={edit ? `SV-Werte ${edit.year} bearbeiten` : ""}>
        {edit && (
          <form onSubmit={saveEdit} className="grid gap-4 sm:grid-cols-2">
            <Field label="BBG RV / AV (€/Monat)"><Input required value={edit.bbg_rv_month} onChange={(e) => setEdit({ ...edit, bbg_rv_month: e.target.value })} /></Field>
            <Field label="BBG KV / PV (€/Monat)"><Input required value={edit.bbg_kv_month} onChange={(e) => setEdit({ ...edit, bbg_kv_month: e.target.value })} /></Field>
            <Field label="Rentenversicherung (%)"><Input required value={edit.rv_rate} onChange={(e) => setEdit({ ...edit, rv_rate: e.target.value })} /></Field>
            <Field label="Arbeitslosenversicherung (%)"><Input required value={edit.av_rate} onChange={(e) => setEdit({ ...edit, av_rate: e.target.value })} /></Field>
            <Field label="Krankenversicherung allgemein (%)"><Input required value={edit.kv_rate} onChange={(e) => setEdit({ ...edit, kv_rate: e.target.value })} /></Field>
            <Field label="Ø Zusatzbeitrag KV (%)"><Input required value={edit.kv_additional_rate} onChange={(e) => setEdit({ ...edit, kv_additional_rate: e.target.value })} /></Field>
            <Field label="Pflegeversicherung (%)"><Input required value={edit.pv_rate} onChange={(e) => setEdit({ ...edit, pv_rate: e.target.value })} /></Field>
            <Field label="Insolvenzgeldumlage U3 (%)"><Input required value={edit.insolvency_levy} onChange={(e) => setEdit({ ...edit, insolvency_levy: e.target.value })} /></Field>
            <Field label="Gesetzlicher Mindestlohn (€/Std.)"><Input required value={edit.minimum_wage} onChange={(e) => setEdit({ ...edit, minimum_wage: e.target.value })} /></Field>
            <Field label="Minijob-Grenze (€/Monat)"><Input required value={edit.minijob_limit} onChange={(e) => setEdit({ ...edit, minijob_limit: e.target.value })} /></Field>
            <Field label="Midijob-Obergrenze (€/Monat)"><Input required value={edit.midijob_upper} onChange={(e) => setEdit({ ...edit, midijob_upper: e.target.value })} /></Field>
            <Field label="Grundfreibetrag (€/Jahr)"><Input required value={edit.basic_allowance} onChange={(e) => setEdit({ ...edit, basic_allowance: e.target.value })} /></Field>
            <div className="flex justify-end gap-2 pt-2 sm:col-span-2">
              <Button type="button" onClick={() => setEdit(null)}>Abbrechen</Button>
              <Button type="submit" variant="primary" disabled={busy}>Speichern</Button>
            </div>
          </form>
        )}
      </Drawer>
    </div>
  );
}
