"use client";

import { ElsterPanel } from "@/components/ElsterPanel";
import { Prepayments, ZmPanel } from "@/components/TaxExtras";
import { useFeedback } from "@/components/Feedback";
import { Fragment, useCallback, useEffect, useMemo, useState } from "react";
import { Alert, Badge, Button, Card, PageHeader, Select } from "@/components/ui";
import { formatEuro } from "@/lib/api";
import { formatDate, HttpError } from "@/lib/http";
import { getCalendar, getOverview, getVat, lockVat, monthLabel, periodLabel, type Calendar, type Overview, type VatReturn } from "@/lib/tax";

function Stat({ label, value, hint, tone }: { label: string; value: string; hint?: string; tone?: "red" | "green" }) {
  const color = tone === "red" ? "text-red-600 dark:text-red-400" : tone === "green" ? "text-emerald-600 dark:text-emerald-400" : "";
  return (
    <Card>
      <p className="text-xs text-slate-500">{label}</p>
      <p className={`mt-1 text-xl font-semibold tabular ${color}`}>{value}</p>
      {hint && <p className="mt-1 text-xs text-slate-500">{hint}</p>}
    </Card>
  );
}

function ProgressBar({ value, limit, label }: { value: string; limit: string; label: string }) {
  const v = Number(value) || 0;
  const lim = Number(limit) || 1;
  const pct = Math.min(100, Math.max(0, (v / lim) * 100));
  const barColor = v > lim ? "bg-red-600" : pct >= 80 ? "bg-amber-500" : "bg-emerald-600";
  return (
    <div>
      <div className="mb-1 flex justify-between text-xs">
        <span className="text-slate-600 dark:text-slate-400">{label}</span>
        <span className="tabular font-medium">
          {formatEuro(value)} / {formatEuro(limit)} ({pct.toFixed(0)} %)
        </span>
      </div>
      <div className="h-2 w-full overflow-hidden rounded-full bg-slate-200 dark:bg-slate-800">
        <div className={`h-full rounded-full transition-all ${barColor}`} style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}

export default function TaxPage() {
  const fb = useFeedback();
  const thisYear = new Date().getFullYear();
  const [year, setYear] = useState(thisYear);
  const [overview, setOverview] = useState<Overview | null>(null);
  const [calendar, setCalendar] = useState<Calendar | null>(null);
  const [spec, setSpec] = useState<string>("");
  const [vat, setVat] = useState<VatReturn | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const setNotice = (m: string | null) => { if (m) fb.toast(m); };
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    setError(null);
    getOverview(year).then(setOverview).catch((e: unknown) => setError(e instanceof HttpError ? e.message : "Laden fehlgeschlagen"));
    getCalendar(year).then(setCalendar).catch(() => undefined);
  }, [year]);
  useEffect(load, [load]);

  const periods = useMemo(() => {
    const fromCal = (calendar?.deadlines ?? []).filter((d) => d.kind === "ustva" && d.period).map((d) => d.period as string);
    if (fromCal.length) return fromCal;
    // Kleinunternehmer haben keine regulären UStVA-Termine – trotzdem Monate/Quartale für §-13b-Prüfung wählbar halten
    return [1, 2, 3, 4].map((q) => `${year}-Q${q}`);
  }, [calendar, year]);

  useEffect(() => {
    if (periods.length && !periods.includes(spec)) {
      const now = new Date();
      const m = now.getMonth() + 1;
      const current = calendar?.filing === "monthly" ? `${now.getFullYear()}-${String(m).padStart(2, "0")}` : `${now.getFullYear()}-Q${Math.ceil(m / 3)}`;
      const ustva = (calendar?.deadlines ?? []).filter((d) => d.kind === "ustva");
      const candidate = ustva.find((d) => d.active && !d.done)?.period ?? (periods.includes(current) ? current : periods[periods.length - 1]);
      setSpec(candidate ?? "");
    }
  }, [periods, spec, calendar]);

  useEffect(() => {
    if (!spec) return;
    getVat(spec).then(setVat).catch((e: unknown) => setError(e instanceof HttpError ? e.message : "Laden fehlgeschlagen"));
  }, [spec]);

  async function lock() {
    if (!vat) return;
    if (!await fb.confirm(`UStVA ${periodLabel(vat.period)} festschreiben und Zeitraum sperren?\n\nZahllast: ${formatEuro(vat.payable)}\n\nSpätere Belege mit Datum in diesem Zeitraum werden automatisch dem nächsten offenen Monat zugeordnet.`)) return;
    setBusy(true);
    setError(null);
    try {
      let res: { ledger_hash: string };
      try {
        res = await lockVat(vat.period);
      } catch (first) {
        const items = first instanceof HttpError && first.status === 409 ? (first.detail as { open_items?: { text: string }[] } | null)?.open_items : undefined;
        if (!items) throw first;
        const ok = await fb.confirm(`Vor der Festschreibung sind noch Punkte offen:\n\n${items.map((i) => `• ${i.text}`).join("\n")}\n\nTrotzdem festschreiben? Die Bestätigung wird mit festgeschrieben; spätere Vorgänge landen in der nächsten offenen Periode.`);
        if (!ok) return;
        res = await lockVat(vat.period, true);
      }
      setNotice(`Zeitraum gesperrt und festgeschrieben (Hash ${res.ledger_hash.slice(0, 12)}…). Übertragt die Kennzahlen jetzt in Mein ELSTER.`);
      setVat(await getVat(vat.period));
      load();
    } catch (e) {
      setError(e instanceof HttpError ? e.message : "Sperren fehlgeschlagen");
    } finally {
      setBusy(false);
    }
  }

  const t = overview?.income_tax;
  const vatPayableYtd = overview?.totals.vat_payable ?? "0";
  const isSmallBiz = Boolean(overview?.small_business);
  const isEuer = overview?.accounting_method === "euer";
  const isCorp = t?.tax_regime === "corp";
  const isFreelancer = t?.tax_regime === "freelancer";
  const isGbr = t?.tax_regime === "gbr";
  const isUg = overview?.legal_form === "UG (haftungsbeschränkt)";

  return (
    <>
      <PageHeader
        title="Steuern"
        description={
          overview
            ? `${overview.legal_form} · ${isEuer ? "EÜR (§ 4 Abs. 3 EStG)" : "Bilanz"} · ${isSmallBiz ? "Kleinunternehmerregelung (§ 19 UStG)" : overview.vat_cash_accounting ? "Ist-Versteuerung (§ 20 UStG)" : "Regelbesteuerung (Soll-Versteuerung)"}`
            : "Gewinn, Steuerrücklagen und Umsatzsteuer-Voranmeldung auf Basis festgeschriebener Rechnungen und gebuchter Belege."
        }
        actions={
          <Select aria-label="Jahr" value={year} onChange={(e) => setYear(Number(e.target.value))} className="w-28">
            {[thisYear - 1, thisYear, thisYear + 1].map((y) => <option key={y} value={y}>{y}</option>)}
          </Select>
        }
      />
      {error && <div className="mb-4"><Alert>{error}</Alert></div>}

      {overview && t && (
        <>
          {isSmallBiz && overview.kleinunternehmer && (
            <Card className="mb-4">
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="font-medium">Kleinunternehmerregelung (§ 19 UStG) – Umsatzgrenzen</h2>
                  <p className="text-xs text-slate-500">Rechtsstand ab 2025 (JStG 2024): max. 25.000 € im Vorjahr und 100.000 € im laufenden Jahr.</p>
                </div>
                <Badge tone={overview.kleinunternehmer.exceeded ? "red" : overview.kleinunternehmer.warning ? "amber" : "green"}>
                  {overview.kleinunternehmer.exceeded ? "Grenze überschritten" : overview.kleinunternehmer.warning ? "Grenze bald erreicht" : "Im Rahmen"}
                </Badge>
              </div>
              <div className="grid gap-4 md:grid-cols-2">
                <ProgressBar label={`Vorjahr ${year - 1} (Grenze für ${year})`} value={overview.kleinunternehmer.prev_year_revenue} limit={overview.kleinunternehmer.prev_limit} />
                <ProgressBar label={`Laufendes Jahr ${year} (harte Jahresgrenze)`} value={overview.kleinunternehmer.current_year_revenue} limit={overview.kleinunternehmer.current_limit} />
              </div>
              {overview.kleinunternehmer.message && (
                <div className="mt-3">
                  <Alert kind={overview.kleinunternehmer.exceeded ? "error" : "warning"}>{overview.kleinunternehmer.message}</Alert>
                </div>
              )}
            </Card>
          )}

          <div className="mb-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <Stat label={isSmallBiz ? `Umsatz ${year} (§ 19 UStG)` : `Umsatz netto ${year}`} value={formatEuro(overview.totals.revenue)} />
            <Stat label="Aufwand / Betriebsausgaben" value={formatEuro(overview.totals.expense)} hint={isSmallBiz ? "inkl. nicht abziehbarer USt" : undefined} />
            <Stat label="Gewinn vor Steuern" value={formatEuro(t.profit_before_tax)} tone={Number(t.profit_before_tax) < 0 ? "red" : "green"} />
            <Stat label="Zurücklegen (Steuern gesamt)" value={formatEuro(overview.reserve_total)} hint={isSmallBiz ? "Ertragsteuern + ggf. § 13b USt" : "Ertragsteuern + offene USt-Zahllast des Jahres"} />
          </div>

          {isEuer && overview.euer && (
            <Card className="mb-4">
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <h2 className="font-medium">EÜR-Übersicht {year} (§ 4 Abs. 3 EStG – Zufluss-/Abflussprinzip)</h2>
                <Badge tone="blue">nach Zahlungsdatum</Badge>
              </div>
              <div className="grid gap-3 text-sm tabular sm:grid-cols-4">
                <div><p className="text-xs text-slate-500">Betriebseinnahmen (bezahlt)</p><p className="font-semibold">{formatEuro(overview.euer.cash_in)}</p></div>
                <div><p className="text-xs text-slate-500">Betriebsausgaben (bezahlt)</p><p className="font-semibold">{formatEuro(overview.euer.cash_out)}</p></div>
                <div><p className="text-xs text-slate-500">davon steuerlich abziehbar</p><p className="font-semibold">{formatEuro(overview.euer.cash_out_deductible)}</p></div>
                <div>
                  <p className="text-xs text-slate-500">EÜR-Gewinn / Überschuss</p>
                  <p className={`font-semibold ${Number(overview.euer.profit) < 0 ? "text-red-600 dark:text-red-400" : "text-emerald-600 dark:text-emerald-400"}`}>
                    {formatEuro(overview.euer.profit)}
                  </p>
                </div>
              </div>
            </Card>
          )}

          <div className="mb-6 grid gap-4 lg:grid-cols-2">
            <Card>
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <h2 className="font-medium">Rücklagen (Schätzung {year})</h2>
                <div className="flex flex-wrap gap-1.5">
                  {t.tax_basis === "euer" && <Badge tone="slate">EÜR-Basis</Badge>}
                  <Badge tone="blue">{overview.legal_form}</Badge>
                </div>
              </div>
              <dl className="space-y-1 text-sm tabular">
                <div className="flex justify-between">
                  <dt className="text-slate-500">{isSmallBiz ? "USt-Zahllast (nur § 13b / igE)" : "Umsatzsteuer-Zahllast (Jahr)"}</dt>
                  <dd>{formatEuro(vatPayableYtd)}</dd>
                </div>
                {isCorp ? (
                  <>
                    <div className="flex justify-between"><dt className="text-slate-500">Körperschaftsteuer ({t.kst_rate.replace(/\.0+$/, "")} %)</dt><dd>{formatEuro(t.kst)}</dd></div>
                    <div className="flex justify-between"><dt className="text-slate-500">Solidaritätszuschlag (5,5 % der KSt)</dt><dd>{formatEuro(t.solz)}</dd></div>
                    <div className="flex justify-between"><dt className="text-slate-500">Gewerbesteuer (3,5 % × {t.trade_tax_multiplier} % auf {formatEuro(t.gewst_base)})</dt><dd>{formatEuro(t.gewst)}</dd></div>
                  </>
                ) : (
                  <>
                    <div className="flex justify-between">
                      <dt className="text-slate-500">
                        {isGbr ? "Einkommensteuer (Orientierung Gesellschafter, § 32a EStG)" : "Einkommensteuer (§ 32a EStG Grundtarif)"}
                      </dt>
                      <dd>{formatEuro(t.est)}</dd>
                    </div>
                    {Number(t.gewst_credit) > 0 && (
                      <div className="flex justify-between text-xs text-emerald-700 dark:text-emerald-400">
                        <dt>↳ davon bereits angerechnete GewSt (§ 35 EStG)</dt>
                        <dd>−{formatEuro(t.gewst_credit)}</dd>
                      </div>
                    )}
                    <div className="flex justify-between"><dt className="text-slate-500">Solidaritätszuschlag (mit Freigrenze)</dt><dd>{formatEuro(t.solz)}</dd></div>
                    {isFreelancer ? (
                      <div className="flex justify-between"><dt className="text-slate-500">Gewerbesteuer (Freiberufler § 18 EStG: befreit)</dt><dd>{formatEuro("0.00")}</dd></div>
                    ) : (
                      <div className="flex justify-between">
                        <dt className="text-slate-500">Gewerbesteuer (nach {formatEuro(t.gewst_allowance)} Freibetrag, {t.trade_tax_multiplier} %)</dt>
                        <dd>{formatEuro(t.gewst)}</dd>
                      </div>
                    )}
                  </>
                )}
                <div className="flex justify-between border-t border-slate-200 pt-1 font-semibold dark:border-slate-700"><dt>Ertragsteuern gesamt</dt><dd>{formatEuro(t.total)}</dd></div>
                <div className="flex justify-between pt-2"><dt className="text-slate-500">Gewinn nach Steuern</dt><dd>{formatEuro(t.profit_after_tax)}</dd></div>
                {isUg && (
                  <div className="flex justify-between"><dt className="text-slate-500">Gesetzliche UG-Rücklage (25 %, bleibt in der Firma)</dt><dd>{formatEuro(t.ug_reserve)}</dd></div>
                )}
              </dl>
              <p className="mt-3 text-xs text-slate-500">
                {isCorp
                  ? "⚠️ Schätzung ohne Hinzurechnungen (§ 8 GewStG) und Vorauszahlungen. Steuerlich abziehbarer Aufwand berücksichtigt (z. B. Bewirtung 70 %)."
                  : isGbr
                    ? "⚠️ Schätzung: Gewerbesteuer fällt auf Ebene der GbR an (24.500 € Freibetrag). Einkommensteuer fällt individuell bei den Gesellschaftern entsprechend ihrer Gewinnanteile an (Grundtarif-Näherung ohne sonstige Einkünfte)."
                    : "⚠️ Schätzung nach Grundtarif (§ 32a EStG) ohne private Sonderausgaben, Vorsorgeaufwendungen, Kirchensteuer oder weitere Einkünfte."}
              </p>
            </Card>

            <Card>
              <h2 className="mb-3 font-medium">Steuerkalender {year}</h2>
              <ul className="max-h-72 space-y-1 overflow-y-auto text-sm">
                {calendar?.deadlines.map((d) => (
                  <li key={`${d.kind}-${d.due}-${d.label}`} className="flex items-center justify-between gap-2">
                    <span><span className="tabular text-slate-500">{formatDate(d.due)}</span> · {d.label}</span>
                    {d.done ? <Badge tone="green">gemeldet</Badge> : d.overdue ? <Badge tone="red">überfällig</Badge> : null}
                  </li>
                ))}
              </ul>
              <p className="mt-3 text-xs text-slate-500">
                {isSmallBiz
                  ? "Kleinunternehmer (§ 19 UStG): Keine regulären UStVA-Termine. Termine auf Werktage verschoben."
                  : `Voranmeldung ${calendar?.filing === "monthly" ? "monatlich" : "vierteljährlich"}${calendar?.extension ? " mit Dauerfristverlängerung" : ""}; Termine auf Werktage verschoben.`}
              </p>
            </Card>
          </div>
        </>
      )}

      <Card className="mb-6">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="font-medium">Umsatzsteuer-Voranmeldung</h2>
            {!vat?.small_business && vat?.vat_cash_accounting && <Badge tone="blue">Ist-Versteuerung (§ 20 UStG)</Badge>}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Select aria-label="Zeitraum" value={spec} onChange={(e) => setSpec(e.target.value)} className="w-48">
              {periods.map((p) => <option key={p} value={p}>{periodLabel(p)}</option>)}
            </Select>
            {vat?.locked ? <Badge tone="green">gesperrt</Badge> : <Button variant="primary" onClick={lock} disabled={busy || !vat?.closable} title={vat?.closable ? "" : "Zeitraum noch nicht abgelaufen"}>Festschreiben & sperren</Button>}
          </div>
        </div>
        {vat?.small_business_note && <div className="mb-3"><Alert kind="info">{vat.small_business_note}</Alert></div>}
        {vat && (
          <div className="overflow-x-auto"><table className="w-full text-sm tabular">
            <thead className="border-b border-slate-200 text-left text-xs text-slate-500 dark:border-slate-800">
              <tr><th className="pb-2 font-medium">Kz</th><th className="pb-2 font-medium">Bezeichnung</th><th className="pb-2 text-right font-medium">Bemessungsgrundlage</th><th className="pb-2 text-right font-medium">Steuer</th></tr>
            </thead>
            <tbody>
              {vat.lines.map((l) => (
                <Fragment key={l.kz}>
                  <tr className={`border-b border-slate-100 dark:border-slate-800 ${l.kz === "83" ? "font-semibold" : ""}`}>
                    <td className="py-2">{l.kz}</td>
                    <td className="py-2">
                      {l.items.length > 0 ? (
                        <button type="button" className="text-left hover:underline" onClick={() => setOpen(open === l.kz ? null : l.kz)} aria-expanded={open === l.kz}>
                          {l.label} <span className="text-xs text-slate-500">({l.items.length})</span>
                        </button>
                      ) : l.label}
                      {l.rounding_difference && l.rounding_difference !== "0.00" && <div className="text-xs text-slate-500">Formular rechnet aus vollen Euro; Rechnungen exakt {formatEuro(l.tax_exact)}</div>}
                    </td>
                    <td className="py-2 text-right">{l.base !== undefined ? `${l.base.replace(/\B(?=(\d{3})+(?!\d))/g, ".")} €` : ""}</td>
                    <td className="py-2 text-right">{l.tax !== undefined ? formatEuro(l.tax) : ""}</td>
                  </tr>
                  {open === l.kz && l.items.map((i) => (
                    <tr key={`${l.kz}-${i.id}`} className="bg-slate-50 text-xs dark:bg-slate-800/40">
                      <td />
                      <td className="py-1 pl-4">{formatDate(i.date)} · {i.type === "invoice" ? "Rechnung" : "Beleg"} {i.ref}</td>
                      <td className="py-1 text-right">{formatEuro(i.base)}</td>
                      <td className="py-1 text-right">{formatEuro(i.tax)}</td>
                    </tr>
                  ))}
                </Fragment>
              ))}
            </tbody>
          </table></div>
        )}
        {vat && <ElsterPanel spec={spec} locked={!!vat.locked} />}
        <p className="mt-3 text-xs text-slate-500">⚠️ Kennzahlen jährlich mit dem amtlichen Vordruck abgleichen; ERiC prüft jeden Datensatz vor der Übermittlung.</p>
      </Card>

      <div className="mb-6 grid gap-4 lg:grid-cols-2">
        <Prepayments year={year} legalForm={overview?.legal_form} smallBusiness={isSmallBiz} />
        <ZmPanel year={year} />
      </div>

      {overview && (
        <Card>
          <h2 className="mb-3 font-medium">Monatsübersicht {year}</h2>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[720px] text-sm tabular">
              <thead className="border-b border-slate-200 text-left text-xs text-slate-500 dark:border-slate-800">
                <tr><th className="pb-2 font-medium">Monat</th><th className="pb-2 text-right font-medium">{isSmallBiz ? "Umsatz" : "Umsatz netto"}</th><th className="pb-2 text-right font-medium">Aufwand</th><th className="pb-2 text-right font-medium">Gewinn</th><th className="pb-2 text-right font-medium">USt</th><th className="pb-2 text-right font-medium">Vorsteuer</th><th className="pb-2 text-right font-medium">Zahllast</th></tr>
              </thead>
              <tbody>
                {overview.months.map((m) => (
                  <tr key={m.month} className="border-b border-slate-100 dark:border-slate-800">
                    <td className="py-1.5">{monthLabel(m.month)}</td>
                    <td className="py-1.5 text-right">{formatEuro(m.revenue)}</td>
                    <td className="py-1.5 text-right">{formatEuro(m.expense)}</td>
                    <td className="py-1.5 text-right">{formatEuro(m.profit)}</td>
                    <td className="py-1.5 text-right">{formatEuro((Number(m.output_tax) + Number(m.rc_tax)).toFixed(2))}</td>
                    <td className="py-1.5 text-right">{formatEuro(m.input_tax)}</td>
                    <td className="py-1.5 text-right">{formatEuro(m.vat_payable)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}
    </>
  );
}
