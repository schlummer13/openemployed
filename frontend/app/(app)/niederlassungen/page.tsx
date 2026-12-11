"use client";

import Link from "next/link";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useUser } from "@/components/AuthGate";
import { useFeedback } from "@/components/Feedback";
import {
  Alert, Badge, Button, Card, CardHeader, Drawer, Empty, Field, Input, PageHeader, PageSkeleton, Select, Stat, Table, Tabs, Textarea,
} from "@/components/ui";
import { formatEuro } from "@/lib/api";
import { todayBerlin } from "@/lib/dates";
import { api, HttpError } from "@/lib/http";
import type { Branch } from "@/lib/types";

interface BranchMetrics {
  id: string;
  code: string;
  name: string;
  city: string | null;
  color: string;
  is_headquarters: boolean;
  revenue_net: string;
  revenue_gross: string;
  invoice_count: number;
  expenses_net: string;
  expenses_gross: string;
  receipt_count: number;
  payroll_cost: string;
  employee_count: number;
  active_projects: number;
  active_contracts: number;
  mrr: string;
  open_receivables: string;
  profit: string;
  margin_pct: string;
  share_revenue_pct: string;
}

interface Analytics {
  from: string;
  to: string;
  branches: BranchMetrics[];
  monthly: { month: string; by_branch: Record<string, { revenue: string; expenses: string }> }[];
  totals: {
    revenue_net: string;
    expenses_net: string;
    payroll_cost: string;
    profit: string;
    margin_pct: string;
    mrr: string;
    open_receivables: string;
    employees: number;
    projects: number;
  };
}

interface BranchReport {
  branch: { id: string; code: string; name: string; city: string | null; color: string; is_headquarters: boolean };
  from: string;
  to: string;
  summary: BranchMetrics | null;
  monthly: { month: string; revenue: string; expenses: string }[];
  top_customers: { name: string; count: number; revenue_net: string }[];
  expenses_by_category: { category: string; count: number; amount: string }[];
  employees: { id: string; name: string; kind: string; gross_month: string | null; active: boolean }[];
  contracts: { id: string; number: string; title: string; amount_net: string; billing_interval: string; status: string }[];
}

const COLORS = ["#2563eb", "#0d9488", "#d97706", "#7c3aed", "#e11d48", "#059669", "#4f46e5", "#0284c7"];
const shortMonth = (m: string) => new Date(`${m}-01T12:00:00Z`).toLocaleDateString("de-DE", { month: "short", timeZone: "Europe/Berlin" });

type Preset = "ytd" | "month" | "quarter" | "prev_year" | "custom";

function rangeFor(preset: Preset): { from: string; to: string } {
  const today = todayBerlin();
  const [y = 2026, m = 1] = today.split("-").map(Number);
  if (preset === "month") return { from: `${y}-${String(m).padStart(2, "0")}-01`, to: today };
  if (preset === "quarter") {
    const qStart = Math.floor((m - 1) / 3) * 3 + 1;
    return { from: `${y}-${String(qStart).padStart(2, "0")}-01`, to: today };
  }
  if (preset === "prev_year") return { from: `${y - 1}-01-01`, to: `${y - 1}-12-31` };
  return { from: `${y}-01-01`, to: today };
}

interface BranchForm {
  id?: string;
  code: string;
  name: string;
  is_headquarters: boolean;
  street: string;
  postal_code: string;
  city: string;
  country_code: string;
  manager_name: string;
  email: string;
  phone: string;
  cost_center: string;
  color: string;
  notes: string;
}

const emptyForm = (index = 0): BranchForm => ({
  code: "", name: "", is_headquarters: false, street: "", postal_code: "", city: "", country_code: "DE",
  manager_name: "", email: "", phone: "", cost_center: "", color: COLORS[index % COLORS.length]!, notes: "",
});

export default function BranchesPage() {
  const me = useUser();
  const canWrite =
    me?.permissions?.admin === "write" ||
    me?.permissions?.accounting === "write" ||
    me?.permissions?.reports === "write";
  const { toast, confirm } = useFeedback();

  const [tab, setTab] = useState<"analytics" | "manage">("analytics");
  const [preset, setPreset] = useState<Preset>("ytd");
  const initial = rangeFor("ytd");
  const [from, setFrom] = useState(initial.from);
  const [to, setTo] = useState(initial.to);

  const [branches, setBranches] = useState<Branch[] | null>(null);
  const [analytics, setAnalytics] = useState<Analytics | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [report, setReport] = useState<BranchReport | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [form, setForm] = useState<BranchForm | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    setError(null);
    void Promise.all([
      api<{ branches: Branch[] }>("GET", "/api/branches?include_archived=true"),
      api<Analytics>("GET", `/api/branches/analytics?from_date=${encodeURIComponent(from)}&to_date=${encodeURIComponent(to)}`),
    ])
      .then(([b, a]) => {
        setBranches(b.branches);
        setAnalytics(a);
      })
      .catch((e) => setError(e instanceof HttpError ? e.message : "Niederlassungen konnten nicht geladen werden"));
  }, [from, to]);

  useEffect(load, [load]);

  useEffect(() => {
    if (!selectedId) { setReport(null); return; }
    void api<BranchReport>(
      "GET",
      `/api/branches/${encodeURIComponent(selectedId)}/report?from_date=${encodeURIComponent(from)}&to_date=${encodeURIComponent(to)}`,
    )
      .then(setReport)
      .catch((e) => toast(e instanceof HttpError ? e.message : "Detailbericht nicht ladbar", "error"));
  }, [selectedId, from, to, toast]);

  const applyPreset = (p: Preset) => {
    setPreset(p);
    if (p !== "custom") {
      const r = rangeFor(p);
      setFrom(r.from);
      setTo(r.to);
    }
  };

  const openEdit = (b: Branch) => setForm({
    id: b.id, code: b.code, name: b.name, is_headquarters: b.is_headquarters,
    street: b.street ?? "", postal_code: b.postal_code ?? "", city: b.city ?? "",
    country_code: b.country_code || "DE", manager_name: b.manager_name ?? "",
    email: b.email ?? "", phone: b.phone ?? "", cost_center: b.cost_center ?? "",
    color: b.color || COLORS[0]!, notes: b.notes ?? "",
  });

  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (!form) return;
    setBusy(true);
    try {
      const payload = {
        code: form.code.trim().toUpperCase(),
        name: form.name.trim(),
        is_headquarters: form.is_headquarters,
        street: form.street.trim() || null,
        postal_code: form.postal_code.trim() || null,
        city: form.city.trim() || null,
        country_code: (form.country_code.trim() || "DE").toUpperCase(),
        manager_name: form.manager_name.trim() || null,
        email: form.email.trim() || null,
        phone: form.phone.trim() || null,
        cost_center: form.cost_center.trim() || null,
        color: form.color,
        notes: form.notes.trim() || null,
      };
      if (form.id) await api("PUT", `/api/branches/${form.id}`, payload);
      else await api("POST", "/api/branches", payload);
      toast(form.id ? "Niederlassung aktualisiert." : "Niederlassung angelegt.");
      setForm(null);
      load();
    } catch (err) {
      toast(err instanceof HttpError ? err.message : "Speichern fehlgeschlagen", "error");
    } finally {
      setBusy(false);
    }
  };

  const toggleArchive = async (b: Branch) => {
    if (!b.archived_at && !(await confirm({ title: `Niederlassung „${b.name}“ archivieren?`, message: "Bestehende Rechnungen, Belege und Auswertungen bleiben unverändert erhalten." }))) return;
    try {
      if (b.archived_at) await api("POST", `/api/branches/${b.id}/restore`);
      else await api("DELETE", `/api/branches/${b.id}`);
      toast(b.archived_at ? "Niederlassung wiederhergestellt." : "Niederlassung archiviert.");
      load();
    } catch (err) {
      toast(err instanceof HttpError ? err.message : "Aktion fehlgeschlagen", "error");
    }
  };

  if (error) return <Alert>{error}</Alert>;
  if (!branches || !analytics) return <PageSkeleton stats={4} rows={5} />;

  const activeBranches = branches.filter((b) => !b.archived_at);
  const maxBar = Math.max(1, ...analytics.branches.flatMap((b) => [Math.abs(Number(b.revenue_net)), Math.abs(Number(b.expenses_net) + Number(b.payroll_cost))]));

  return (
    <>
      <PageHeader
        title="Niederlassungen"
        eyebrow="Standort-Controlling"
        description="Mehrere Niederlassungen und Betriebsstätten unter einer Firma verwalten und Umsatz, Kosten, Personal sowie Ergebnis je Standort vergleichen."
        actions={
          <div className="flex flex-wrap gap-2">
            {canWrite && (
              <Button variant="primary" onClick={() => setForm(emptyForm(activeBranches.length))}>+ Niederlassung</Button>
            )}
          </div>
        }
      />

      <div className="mb-6 flex flex-wrap items-center justify-between gap-3">
        <Tabs
          value={tab}
          onChange={setTab}
          items={[
            { value: "analytics", label: `Standort-Analyse (${analytics.branches.length})` },
            { value: "manage", label: `Standorte verwalten (${activeBranches.length})` },
          ]}
        />
        {tab === "analytics" && (
          <div className="flex flex-wrap items-center gap-2">
            <Select aria-label="Zeitraum" value={preset} onChange={(e) => applyPreset(e.target.value as Preset)} className="!w-44">
              <option value="ytd">Laufendes Jahr</option>
              <option value="month">Laufender Monat</option>
              <option value="quarter">Aktuelles Quartal</option>
              <option value="prev_year">Vorjahr</option>
              <option value="custom">Eigener Zeitraum</option>
            </Select>
            {preset === "custom" && (
              <>
                <Input aria-label="Von" type="date" value={from} onChange={(e) => setFrom(e.target.value)} className="!w-40" />
                <Input aria-label="Bis" type="date" value={to} onChange={(e) => setTo(e.target.value)} className="!w-40" />
              </>
            )}
          </div>
        )}
      </div>

      {tab === "analytics" && (
        <div className="grid gap-6">
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <Stat label="Gesamtumsatz (netto)" value={formatEuro(analytics.totals.revenue_net)} hint={`${from} bis ${to}`} />
            <Stat label="Kosten (Belege + Personal)" value={formatEuro(Number(analytics.totals.expenses_net) + Number(analytics.totals.payroll_cost))} hint={`davon Personal ${formatEuro(analytics.totals.payroll_cost)}`} />
            <Stat label="Ergebnis gesamt" value={formatEuro(analytics.totals.profit)} hint={`Marge ${analytics.totals.margin_pct.replace(".", ",")} %`} />
            <Stat label="MRR / Offene Forderungen" value={formatEuro(analytics.totals.mrr)} hint={`Offen: ${formatEuro(analytics.totals.open_receivables)}`} />
          </div>

          {analytics.branches.length === 0 ? (
            <Card>
              <Empty>
                Noch keine Niederlassungen angelegt. Lege deine Standorte an (z. B. Hauptsitz Berlin, Filiale München) und ordne Rechnungen, Belege, Verträge, Mitarbeiter und Projekte zu.
              </Empty>
              {canWrite && (
                <div className="mt-3 flex justify-center">
                  <Button variant="primary" onClick={() => setForm(emptyForm(0))}>Erste Niederlassung anlegen</Button>
                </div>
              )}
            </Card>
          ) : (
            <>
              <Card>
                <CardHeader
                  title="Umsatz vs. Gesamtkosten pro Niederlassung"
                  description="Klicke auf einen Standort für den vollständigen Detailbericht (Top-Kunden, Kostenarten, Monatsverlauf, Personal)."
                />
                <div className="space-y-4">
                  {analytics.branches.map((b) => {
                    const rev = Number(b.revenue_net);
                    const cost = Number(b.expenses_net) + Number(b.payroll_cost);
                    const prof = Number(b.profit);
                    const selected = selectedId === b.id;
                    return (
                      <button
                        key={b.id}
                        type="button"
                        onClick={() => setSelectedId(selected ? null : b.id)}
                        className={`block w-full rounded-xl border p-3.5 text-left transition ${selected ? "border-brand-500 bg-brand-50/40 dark:bg-brand-500/10" : "border-slate-200/80 hover:border-slate-300 dark:border-white/10"}`}
                      >
                        <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                          <div className="flex items-center gap-2">
                            <span className="size-3 rounded-full" style={{ backgroundColor: b.color }} />
                            <span className="font-semibold">{b.name}</span>
                            <Badge>{b.code}</Badge>
                            {b.is_headquarters && <Badge tone="blue">Hauptsitz</Badge>}
                            {b.city && <span className="text-xs text-slate-500">{b.city}</span>}
                          </div>
                          <div className="flex items-center gap-4 text-sm tabular">
                            <span>Umsatz <strong>{formatEuro(b.revenue_net)}</strong> ({b.share_revenue_pct.replace(".", ",")} %)</span>
                            <span className={prof >= 0 ? "font-semibold text-emerald-700 dark:text-emerald-400" : "font-semibold text-red-600"}>
                              Ergebnis {formatEuro(b.profit)} ({b.margin_pct.replace(".", ",")} %)
                            </span>
                          </div>
                        </div>
                        <div className="space-y-1.5">
                          <div className="flex items-center gap-2 text-xs">
                            <span className="w-16 text-slate-500">Umsatz</span>
                            <div className="h-2.5 flex-1 overflow-hidden rounded-full bg-slate-100 dark:bg-white/5">
                              <div className="h-full rounded-full" style={{ width: `${Math.max(1, (rev / maxBar) * 100)}%`, backgroundColor: b.color }} />
                            </div>
                          </div>
                          <div className="flex items-center gap-2 text-xs">
                            <span className="w-16 text-slate-500">Kosten</span>
                            <div className="h-2.5 flex-1 overflow-hidden rounded-full bg-slate-100 dark:bg-white/5">
                              <div className="h-full rounded-full bg-slate-400 dark:bg-slate-500" style={{ width: `${Math.max(cost > 0 ? 1 : 0, (cost / maxBar) * 100)}%` }} />
                            </div>
                          </div>
                        </div>
                      </button>
                    );
                  })}
                </div>
              </Card>

              <Card>
                <CardHeader title="Standort-Vergleichstabelle" description="Alle Kennzahlen nebeneinander (Netto-Werte)" />
                <Table head={<tr><th>Niederlassung</th><th className="text-right">Umsatz netto</th><th className="text-right">Anteil</th><th className="text-right">Belege</th><th className="text-right">Personal</th><th className="text-right">Ergebnis</th><th className="text-right">Marge</th><th className="text-right">MRR</th><th className="text-right">Team</th><th /></tr>}>
                  {analytics.branches.map((b) => (
                    <tr key={b.id} className="hover:bg-slate-50/70 dark:hover:bg-white/[0.02]">
                      <td className="px-4 py-2.5">
                        <div className="flex items-center gap-2">
                          <span className="size-2.5 shrink-0 rounded-full" style={{ backgroundColor: b.color }} />
                          <span className="font-medium">{b.name}</span>
                          <span className="font-mono text-xs text-slate-400">{b.code}</span>
                        </div>
                      </td>
                      <td className="px-4 py-2.5 text-right tabular">{formatEuro(b.revenue_net)}</td>
                      <td className="px-4 py-2.5 text-right tabular text-slate-500">{b.share_revenue_pct.replace(".", ",")} %</td>
                      <td className="px-4 py-2.5 text-right tabular">{formatEuro(b.expenses_net)}</td>
                      <td className="px-4 py-2.5 text-right tabular">{formatEuro(b.payroll_cost)}</td>
                      <td className={`px-4 py-2.5 text-right font-semibold tabular ${Number(b.profit) >= 0 ? "text-emerald-700 dark:text-emerald-400" : "text-red-600"}`}>{formatEuro(b.profit)}</td>
                      <td className="px-4 py-2.5 text-right tabular text-slate-500">{b.margin_pct.replace(".", ",")} %</td>
                      <td className="px-4 py-2.5 text-right tabular">{formatEuro(b.mrr)}</td>
                      <td className="px-4 py-2.5 text-right tabular">{b.employee_count}</td>
                      <td className="px-4 py-2.5 text-right">
                        <Button className="!px-2.5 !h-7 !py-0 !text-xs" onClick={() => setSelectedId(b.id)}>Details</Button>
                      </td>
                    </tr>
                  ))}
                </Table>
              </Card>

              {report && (
                <Card>
                  <CardHeader
                    title={`Detailanalyse: ${report.branch.name}`}
                    description={`Zeitraum ${report.from} bis ${report.to}`}
                    actions={
                      <div className="flex gap-2">
                        {report.branch.id !== "unassigned" && (
                          <Link href="/auswertungen" className="rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-medium hover:bg-slate-50 dark:border-white/10">
                            Zur Standort-BWA →
                          </Link>
                        )}
                        <Button className="!px-2.5 !h-7 !py-0 !text-xs" onClick={() => setSelectedId(null)}>Schließen</Button>
                      </div>
                    }
                  />
                  <div className="grid gap-6 lg:grid-cols-2">
                    <div>
                      <h3 className="mb-2 text-sm font-semibold">Monatsverlauf (Umsatz vs. Ausgaben)</h3>
                      {report.monthly.length === 0 ? (
                        <p className="text-sm text-slate-500">Keine Monatsdaten im Zeitraum.</p>
                      ) : (
                        <div className="flex h-36 items-end gap-2">
                          {(() => {
                            const mMax = Math.max(1, ...report.monthly.flatMap((m) => [Number(m.revenue), Number(m.expenses)]));
                            return report.monthly.map((m) => (
                              <div key={m.month} className="flex min-w-0 flex-1 flex-col items-center gap-1">
                                <div className="flex h-28 w-full items-end justify-center gap-0.5">
                                  <div className="w-1/2 max-w-4 rounded-t" style={{ height: `${(Number(m.revenue) / mMax) * 100}%`, backgroundColor: report.branch.color }} title={`Umsatz ${formatEuro(m.revenue)}`} />
                                  <div className="w-1/2 max-w-4 rounded-t bg-slate-300 dark:bg-slate-600" style={{ height: `${(Number(m.expenses) / mMax) * 100}%`, backgroundColor: undefined }} title={`Ausgaben ${formatEuro(m.expenses)}`} />
                                </div>
                                <span className="truncate text-[10px] text-slate-500">{shortMonth(m.month)}</span>
                              </div>
                            ));
                          })()}
                        </div>
                      )}
                    </div>

                    <div>
                      <h3 className="mb-2 text-sm font-semibold">Top-Kunden am Standort</h3>
                      {report.top_customers.length === 0 ? (
                        <p className="text-sm text-slate-500">Keine Rechnungen im Zeitraum.</p>
                      ) : (
                        <ul className="divide-y divide-slate-100 text-sm dark:divide-white/5">
                          {report.top_customers.map((c) => (
                            <li key={c.name} className="flex items-center justify-between py-1.5">
                              <span className="truncate">{c.name} <span className="text-xs text-slate-400">({c.count})</span></span>
                              <span className="font-medium tabular">{formatEuro(c.revenue_net)}</span>
                            </li>
                          ))}
                        </ul>
                      )}
                    </div>

                    <div>
                      <h3 className="mb-2 text-sm font-semibold">Ausgaben nach Kategorie</h3>
                      {report.expenses_by_category.length === 0 ? (
                        <p className="text-sm text-slate-500">Keine gebuchten Belege im Zeitraum.</p>
                      ) : (
                        <ul className="divide-y divide-slate-100 text-sm dark:divide-white/5">
                          {report.expenses_by_category.map((c) => (
                            <li key={c.category} className="flex items-center justify-between py-1.5">
                              <span>{c.category} <span className="text-xs text-slate-400">({c.count})</span></span>
                              <span className="font-medium tabular">{formatEuro(c.amount)}</span>
                            </li>
                          ))}
                        </ul>
                      )}
                    </div>

                    <div>
                      <h3 className="mb-2 text-sm font-semibold">Team & aktive Verträge</h3>
                      <p className="mb-2 text-xs text-slate-500">{report.employees.length} Mitarbeiter · {report.contracts.length} aktive Verträge</p>
                      <ul className="divide-y divide-slate-100 text-sm dark:divide-white/5">
                        {report.employees.slice(0, 6).map((e) => (
                          <li key={e.id} className="flex items-center justify-between py-1">
                            <span>{e.name}</span>
                            <Badge tone={e.active ? "green" : "slate"}>{e.kind}</Badge>
                          </li>
                        ))}
                        {report.contracts.slice(0, 5).map((ct) => (
                          <li key={ct.id} className="flex items-center justify-between py-1 text-slate-600 dark:text-slate-300">
                            <span className="truncate">{ct.number} · {ct.title}</span>
                            <span className="tabular">{formatEuro(ct.amount_net)}</span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  </div>
                </Card>
              )}
            </>
          )}
        </div>
      )}

      {tab === "manage" && (
        <Card>
          <CardHeader
            title="Standorte & Betriebsstätten"
            description="Alle Niederlassungen laufen unter der aktuellen Firma (ein gemeinsamer Mandant / Steuernummer / Jahresabschluss) und lassen sich im Controlling getrennt auswerten."
            actions={canWrite ? <Button variant="primary" onClick={() => setForm(emptyForm(activeBranches.length))}>+ Niederlassung</Button> : undefined}
          />
          {branches.length === 0 ? (
            <Empty>Noch keine Niederlassungen. Lege deinen ersten Standort an, z. B. Hauptsitz oder Filiale.</Empty>
          ) : (
            <Table head={<tr><th>Kürzel</th><th>Name</th><th>Standort</th><th>Leitung</th><th>Kostenstelle</th><th>Status</th><th /></tr>}>
              {branches.map((b) => (
                <tr key={b.id}>
                  <td className="px-4 py-2.5 font-mono text-xs">
                    <span className="mr-2 inline-block size-2.5 rounded-full align-middle" style={{ backgroundColor: b.color }} />
                    {b.code}
                  </td>
                  <td className="px-4 py-2.5 font-medium">
                    {b.name} {b.is_headquarters && <Badge tone="blue">Hauptsitz</Badge>}
                  </td>
                  <td className="px-4 py-2.5 text-slate-500">{[b.postal_code, b.city].filter(Boolean).join(" ") || "–"}</td>
                  <td className="px-4 py-2.5 text-slate-500">{b.manager_name || "–"}</td>
                  <td className="px-4 py-2.5 font-mono text-xs text-slate-500">{b.cost_center || "–"}</td>
                  <td className="px-4 py-2.5"><Badge tone={b.archived_at ? "slate" : "green"}>{b.archived_at ? "Archiviert" : "Aktiv"}</Badge></td>
                  <td className="px-4 py-2.5 text-right">
                    {canWrite && (
                      <div className="flex justify-end gap-1.5">
                        <Button className="!px-2.5 !h-7 !py-0 !text-xs" onClick={() => openEdit(b)}>Bearbeiten</Button>
                        <Button className="!px-2.5 !h-7 !py-0 !text-xs" onClick={() => void toggleArchive(b)}>{b.archived_at ? "Reaktivieren" : "Archivieren"}</Button>
                      </div>
                    )}
                  </td>
                </tr>
              ))}
            </Table>
          )}
        </Card>
      )}

      <Drawer open={!!form} onClose={() => setForm(null)} title={form?.id ? "Niederlassung bearbeiten" : "Neue Niederlassung"}>
        {form && (
          <form onSubmit={save} className="space-y-4">
            <div className="grid gap-3 sm:grid-cols-3">
              <Field label="Kürzel" hint="z. B. BER, MUC, HQ">
                <Input required maxLength={20} value={form.code} onChange={(e) => setForm({ ...form, code: e.target.value.toUpperCase() })} placeholder="BER" />
              </Field>
              <Field label="Name der Niederlassung" className="sm:col-span-2">
                <Input required maxLength={150} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="Niederlassung Berlin" />
              </Field>
            </div>
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={form.is_headquarters} onChange={(e) => setForm({ ...form, is_headquarters: e.target.checked })} />
              Als Hauptsitz / Zentrale markieren
            </label>
            <div className="grid gap-3 sm:grid-cols-3">
              <Field label="Straße & Hausnummer" className="sm:col-span-3">
                <Input maxLength={200} value={form.street} onChange={(e) => setForm({ ...form, street: e.target.value })} />
              </Field>
              <Field label="PLZ">
                <Input maxLength={20} value={form.postal_code} onChange={(e) => setForm({ ...form, postal_code: e.target.value })} />
              </Field>
              <Field label="Ort" className="sm:col-span-2">
                <Input maxLength={100} value={form.city} onChange={(e) => setForm({ ...form, city: e.target.value })} />
              </Field>
            </div>
            <div className="grid gap-3 sm:grid-cols-2">
              <Field label="Standortleitung">
                <Input maxLength={150} value={form.manager_name} onChange={(e) => setForm({ ...form, manager_name: e.target.value })} />
              </Field>
              <Field label="DATEV-Kostenstelle (KOST1)" hint="optional">
                <Input maxLength={32} value={form.cost_center} onChange={(e) => setForm({ ...form, cost_center: e.target.value })} placeholder="100" />
              </Field>
              <Field label="E-Mail">
                <Input type="email" maxLength={200} value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />
              </Field>
              <Field label="Telefon">
                <Input maxLength={50} value={form.phone} onChange={(e) => setForm({ ...form, phone: e.target.value })} />
              </Field>
            </div>
            <Field label="Farbe in Diagrammen">
              <div className="flex flex-wrap gap-2">
                {COLORS.map((c) => (
                  <button
                    key={c}
                    type="button"
                    aria-label={`Farbe ${c}`}
                    onClick={() => setForm({ ...form, color: c })}
                    className={`size-7 rounded-full border-2 ${form.color === c ? "border-slate-900 dark:border-white scale-110" : "border-transparent"}`}
                    style={{ backgroundColor: c }}
                  />
                ))}
              </div>
            </Field>
            <Field label="Notizen">
              <Textarea rows={3} value={form.notes} onChange={(e) => setForm({ ...form, notes: e.target.value })} />
            </Field>
            <div className="flex justify-end gap-2 pt-2">
              <Button type="button" onClick={() => setForm(null)}>Abbrechen</Button>
              <Button type="submit" variant="primary" disabled={busy}>{busy ? "Speichere …" : "Speichern"}</Button>
            </div>
          </form>
        )}
      </Drawer>
    </>
  );
}
