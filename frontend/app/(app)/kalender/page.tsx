"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { useFeedback } from "@/components/Feedback";
import {
  Alert,
  Badge,
  Button,
  Card,
  Drawer,
  Empty,
  Field,
  Input,
  PageHeader,
  Select,
  Tabs,
  Textarea,
  inputClass,
} from "@/components/ui";
import { formatEuro, toApiDecimal } from "@/lib/api";
import { convertPrice, rateOf } from "@/lib/decimal";
import { api, HttpError, todayIso } from "@/lib/http";
import {
  TAX_CASES,
  UNITS,
  unitLabel,
  type Branch,
  type CompanyProfile,
  type Customer,
  type Product,
} from "@/lib/types";

type Status = "scheduled" | "confirmed" | "completed" | "cancelled";
type ViewMode = "month" | "week" | "list";

interface AppointmentItem {
  position?: number;
  product_id: string | null;
  description: string;
  quantity: string;
  unit_code: string;
  unit_price: string;
  tax_case: string;
}

interface Appointment {
  id: string;
  title: string;
  customer_id: string | null;
  customer_name: string | null;
  customer_number: string | null;
  customer_type: "b2b" | "b2c" | null;
  branch_id: string | null;
  branch_name: string | null;
  branch_code: string | null;
  branch_color: string | null;
  assignee_name: string | null;
  location: string | null;
  starts_at: string;
  ends_at: string;
  status: Status;
  color: string;
  notes: string | null;
  invoice_id: string | null;
  invoice_number: string | null;
  invoice_status: string | null;
  price_mode: "net" | "gross";
  total_net: string;
  total_tax: string;
  total_gross: string;
  items: AppointmentItem[];
  conflicts?: { id: string; title: string; starts_at: string; ends_at: string }[];
}

interface FormRow extends AppointmentItem {
  key: number;
}

interface FormState {
  id: string | null;
  title: string;
  customer_id: string;
  branch_id: string;
  assignee_name: string;
  location: string;
  date: string;
  start_time: string;
  end_time: string;
  status: Status;
  color: string;
  notes: string;
  items: FormRow[];
  invoice_id: string | null;
  invoice_number: string | null;
}

const STATUS_META: Record<Status, { label: string; tone: "blue" | "green" | "slate" | "red" }> = {
  scheduled: { label: "Geplant", tone: "blue" },
  confirmed: { label: "Bestätigt", tone: "green" },
  completed: { label: "Abgeschlossen", tone: "slate" },
  cancelled: { label: "Abgesagt", tone: "red" },
};

const COLORS = ["#2563eb", "#0d9488", "#7c3aed", "#d97706", "#dc2626", "#475569"];
const WEEKDAYS = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"];
const MONTH_NAMES = [
  "Januar", "Februar", "März", "April", "Mai", "Juni",
  "Juli", "August", "September", "Oktober", "November", "Dezember",
];

let rowKey = 1;

function isoOf(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function toGerman(v: string): string {
  const trimmed = v.includes(".") ? v.replace(/0+$/, "").replace(/\.$/, "") : v;
  return trimmed.replace(".", ",");
}

const BERLIN_DATE_FMT = new Intl.DateTimeFormat("sv-SE", { timeZone: "Europe/Berlin", year: "numeric", month: "2-digit", day: "2-digit" });
const BERLIN_TIME_FMT = new Intl.DateTimeFormat("de-DE", { timeZone: "Europe/Berlin", hour: "2-digit", minute: "2-digit", hour12: false });

function localDatePart(iso: string): string {
  return BERLIN_DATE_FMT.format(new Date(iso));
}

function localTimePart(iso: string): string {
  return BERLIN_TIME_FMT.format(new Date(iso));
}

function mondayOf(d: Date): Date {
  const copy = new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const wd = (copy.getDay() + 6) % 7; // Mo=0..So=6
  copy.setDate(copy.getDate() - wd);
  return copy;
}

function addDays(d: Date, n: number): Date {
  const copy = new Date(d.getFullYear(), d.getMonth(), d.getDate());
  copy.setDate(copy.getDate() + n);
  return copy;
}

function emptyForm(dateIso: string): FormState {
  return {
    id: null,
    title: "",
    customer_id: "",
    branch_id: "",
    assignee_name: "",
    location: "",
    date: dateIso,
    start_time: "09:00",
    end_time: "10:00",
    status: "scheduled",
    color: "#2563eb",
    notes: "",
    items: [],
    invoice_id: null,
    invoice_number: null,
  };
}

function toForm(a: Appointment): FormState {
  return {
    id: a.id,
    title: a.title,
    customer_id: a.customer_id ?? "",
    branch_id: a.branch_id ?? "",
    assignee_name: a.assignee_name ?? "",
    location: a.location ?? "",
    date: localDatePart(a.starts_at),
    start_time: localTimePart(a.starts_at),
    end_time: localTimePart(a.ends_at),
    status: a.status,
    color: a.color || "#2563eb",
    notes: a.notes ?? "",
    invoice_id: a.invoice_id,
    invoice_number: a.invoice_number,
    items: a.items.map((it) => ({
      ...it,
      key: rowKey++,
      quantity: toGerman(it.quantity),
      unit_price: toGerman(it.unit_price),
    })),
  };
}

export default function CalendarPage() {
  const router = useRouter();
  const fb = useFeedback();

  const [view, setView] = useState<ViewMode>("month");
  const [cursor, setCursor] = useState<Date>(() => new Date());
  const [appointments, setAppointments] = useState<Appointment[]>([]);
  const [customers, setCustomers] = useState<Customer[]>([]);
  const [products, setProducts] = useState<Product[]>([]);
  const [branches, setBranches] = useState<Branch[]>([]);
  const [smallBusiness, setSmallBusiness] = useState(false);

  const [filterCustomer, setFilterCustomer] = useState("");
  const [filterBranch, setFilterBranch] = useState("");
  const [onlyUnbilled, setOnlyUnbilled] = useState(false);

  const [form, setForm] = useState<FormState | null>(null);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // Zeitraum abhängig von der Ansicht
  const range = useMemo(() => {
    if (view === "week") {
      const start = mondayOf(cursor);
      const end = addDays(start, 6);
      return { start, end, days: Array.from({ length: 7 }, (_, i) => addDays(start, i)) };
    }
    const firstOfMonth = new Date(cursor.getFullYear(), cursor.getMonth(), 1);
    const lastOfMonth = new Date(cursor.getFullYear(), cursor.getMonth() + 1, 0);
    const gridStart = mondayOf(firstOfMonth);
    const gridEnd = addDays(mondayOf(lastOfMonth), 6);
    const days: Date[] = [];
    for (let d = gridStart; d <= gridEnd; d = addDays(d, 1)) days.push(d);
    return { start: gridStart, end: gridEnd, days };
  }, [view, cursor]);

  const loadAppointments = useCallback(() => {
    const qs = new URLSearchParams({
      date_from: isoOf(range.start),
      date_to: isoOf(range.end),
    });
    if (filterCustomer) qs.set("customer_id", filterCustomer);
    if (filterBranch) qs.set("branch_id", filterBranch);
    if (onlyUnbilled) qs.set("unbilled_only", "true");
    void api<{ appointments: Appointment[] }>("GET", `/api/appointments?${qs.toString()}`)
      .then((r) => {
        setAppointments(Array.isArray(r?.appointments) ? r.appointments : []);
        setSelectedIds(new Set());
      })
      .catch((e: unknown) => setError(e instanceof HttpError ? e.message : "Termine konnten nicht geladen werden"));
  }, [range.start, range.end, filterCustomer, filterBranch, onlyUnbilled]);

  useEffect(() => {
    loadAppointments();
  }, [loadAppointments]);

  useEffect(() => {
    void api<Customer[]>("GET", "/api/customers").then((r) => setCustomers(Array.isArray(r) ? r : [])).catch(() => undefined);
    void api<Product[]>("GET", "/api/products").then((r) => setProducts(Array.isArray(r) ? r : [])).catch(() => undefined);
    void api<{ branches?: Branch[] } | Branch[]>("GET", "/api/branches")
      .then((r) => setBranches(Array.isArray(r) ? r : (r?.branches ?? [])))
      .catch(() => undefined);
    void api<CompanyProfile | null>("GET", "/api/company-profile")
      .then((p) => setSmallBusiness(Boolean(p?.small_business)))
      .catch(() => undefined);
  }, []);

  const byDay = useMemo(() => {
    const map = new Map<string, Appointment[]>();
    for (const a of appointments) {
      const k = localDatePart(a.starts_at);
      const list = map.get(k) ?? [];
      list.push(a);
      map.set(k, list);
    }
    return map;
  }, [appointments]);

  const stats = useMemo(() => {
    const active = appointments.filter((a) => a.status !== "cancelled");
    const unbilled = active.filter((a) => !a.invoice_id && a.items.length > 0);
    const unbilledSum = unbilled.reduce((s, a) => s + Number(a.total_gross || 0), 0);
    const billedCount = active.filter((a) => a.invoice_id).length;
    return { total: active.length, unbilledCount: unbilled.length, unbilledSum, billedCount };
  }, [appointments]);

  function step(dir: -1 | 1) {
    setCursor((d) =>
      view === "week" ? addDays(d, dir * 7) : new Date(d.getFullYear(), d.getMonth() + dir, 1),
    );
  }

  const formCustomer = customers.find((c) => c.id === form?.customer_id);
  const formPriceMode: "net" | "gross" = formCustomer?.customer_type === "b2c" ? "gross" : "net";
  const isLockedBilled = Boolean(form?.invoice_id);

  function handleCustomerChange(nextCustomerId: string) {
    if (!form) return;
    const prevMode: "net" | "gross" = formPriceMode;
    const nextCustomer = customers.find((c) => c.id === nextCustomerId);
    const nextMode: "net" | "gross" = nextCustomer?.customer_type === "b2c" ? "gross" : "net";
    const items =
      !smallBusiness && prevMode !== nextMode
        ? form.items.map((it) => {
            const raw = toApiDecimal(it.unit_price || "0");
            const converted = raw ? convertPrice(raw, rateOf(it.tax_case), prevMode, nextMode) : it.unit_price;
            return { ...it, unit_price: raw ? toGerman(converted) : it.unit_price };
          })
        : form.items;
    setForm({ ...form, customer_id: nextCustomerId, items });
  }

  function addProductToForm(productId: string) {
    const p = products.find((x) => x.id === productId);
    if (!p || !form) return;
    const taxCase = smallBusiness ? "OUT_KLEINUNTERNEHMER" : p.tax_case;
    const price = smallBusiness ? p.price : convertPrice(p.price, rateOf(p.tax_case), p.price_basis, formPriceMode);
    setForm({
      ...form,
      title: form.title || p.name,
      items: [
        ...form.items,
        {
          key: rowKey++,
          product_id: p.id,
          description: p.name,
          quantity: "1",
          unit_code: p.unit_code,
          unit_price: toGerman(price),
          tax_case: taxCase,
        },
      ],
    });
  }

  function addFreeItemToForm() {
    if (!form) return;
    setForm({
      ...form,
      items: [
        ...form.items,
        {
          key: rowKey++,
          product_id: null,
          description: "",
          quantity: "1",
          unit_code: "HUR",
          unit_price: "",
          tax_case: smallBusiness ? "OUT_KLEINUNTERNEHMER" : "OUT_DE_19",
        },
      ],
    });
  }

  const formTotalEstimate = useMemo(() => {
    if (!form) return 0;
    return form.items.reduce((sum, it) => {
      const q = Number(toApiDecimal(it.quantity || "0"));
      const p = Number(toApiDecimal(it.unit_price || "0"));
      return Number.isFinite(q) && Number.isFinite(p) ? sum + q * p : sum;
    }, 0);
  }, [form]);

  async function saveForm(e: FormEvent) {
    e.preventDefault();
    if (!form) return;
    setBusy(true);
    setError(null);
    try {
      // Naiver Zeitstempel wird vom Backend eindeutig in Europe/Berlin interpretiert (kein Browser-TZ-Versatz)
      const startsAt = `${form.date}T${form.start_time}:00`;
      const endsAt = `${form.date}T${form.end_time}:00`;
      const body = {
        title: form.title,
        customer_id: form.customer_id || null,
        branch_id: form.branch_id || null,
        assignee_name: form.assignee_name || null,
        location: form.location || null,
        starts_at: startsAt,
        ends_at: endsAt,
        status: form.status,
        color: form.color,
        notes: form.notes || null,
        items: form.items.map(({ key: _k, position: _p, ...it }) => ({
          ...it,
          tax_case: smallBusiness ? "OUT_KLEINUNTERNEHMER" : it.tax_case,
          quantity: toApiDecimal(it.quantity),
          unit_price: toApiDecimal(it.unit_price || "0"),
        })),
      };
      const saved = form.id
        ? await api<Appointment>("PUT", `/api/appointments/${form.id}`, body)
        : await api<Appointment>("POST", "/api/appointments", body);
      if (saved.conflicts && saved.conflicts.length > 0) {
        fb.toast(`Gespeichert – Hinweis: Überschneidung mit ${saved.conflicts.length} anderem Termin.`, "info");
      } else {
        fb.toast(form.id ? "Termin aktualisiert." : "Termin angelegt.");
      }
      setForm(null);
      loadAppointments();
    } catch (err) {
      setError(err instanceof HttpError ? err.message : "Speichern fehlgeschlagen");
    } finally {
      setBusy(false);
    }
  }

  async function removeAppointment(id: string) {
    if (!(await fb.confirm({ title: "Termin löschen?", tone: "danger", confirmLabel: "Löschen", message: "Der Termin wird dauerhaft entfernt." }))) return;
    setBusy(true);
    try {
      await api("DELETE", `/api/appointments/${id}`);
      fb.toast("Termin gelöscht.");
      setForm(null);
      loadAppointments();
    } catch (err) {
      fb.toast(err instanceof HttpError ? err.message : "Löschen fehlgeschlagen", "error");
    } finally {
      setBusy(false);
    }
  }

  async function billSingle(a: Appointment | FormState) {
    if (!a.id) return;
    setBusy(true);
    try {
      const res = await api<{ invoice_id: string }>("POST", `/api/appointments/${a.id}/bill`);
      fb.toast("Rechnungsentwurf aus Termin erstellt.");
      router.push(`/rechnungen/${res.invoice_id}?gespeichert=1`);
    } catch (err) {
      fb.toast(err instanceof HttpError ? err.message : "Abrechnung fehlgeschlagen", "error");
    } finally {
      setBusy(false);
    }
  }

  async function billSelected() {
    const ids = Array.from(selectedIds);
    if (!ids.length) return;
    setBusy(true);
    try {
      const res = await api<{ invoice_id: string; billed_count: number }>("POST", "/api/appointments/bill-batch", {
        appointment_ids: ids,
      });
      fb.toast(`Sammelrechnung aus ${res.billed_count} Termin(en) erstellt.`);
      router.push(`/rechnungen/${res.invoice_id}?gespeichert=1`);
    } catch (err) {
      fb.toast(err instanceof HttpError ? err.message : "Sammelrechnung fehlgeschlagen", "error");
    } finally {
      setBusy(false);
    }
  }

  const todayStr = todayIso();
  const periodTitle =
    view === "week"
      ? `${range.start.toLocaleDateString("de-DE")} – ${range.end.toLocaleDateString("de-DE")}`
      : `${MONTH_NAMES[cursor.getMonth()]} ${cursor.getFullYear()}`;
  const icsUrl = `/api/appointments/export.ics?date_from=${isoOf(range.start)}&date_to=${isoOf(range.end)}${filterBranch ? `&branch_id=${filterBranch}` : ""}`;

  return (
    <>
      <PageHeader
        title="Terminkalender"
        description="Kundentermine planen, Dienstleistungen & Produkte direkt zuordnen und per Klick als Rechnung abrechnen."
        actions={
          <div className="flex flex-wrap gap-2">
            <a
              href={icsUrl}
              className="inline-flex h-9 items-center rounded-lg border border-slate-200 bg-white px-3 text-sm font-medium text-slate-700 hover:bg-slate-50 dark:border-slate-700 dark:bg-slate-900 dark:text-slate-200"
            >
              .ics Export
            </a>
            <Button variant="primary" onClick={() => { setError(null); setForm(emptyForm(todayStr)); }}>
              + Neuer Termin
            </Button>
          </div>
        }
      />

      {error && !form && <div className="mb-4"><Alert>{error}</Alert></div>}

      <div className="mb-4 grid gap-3 sm:grid-cols-3">
        <Card>
          <p className="text-xs text-slate-500">Termine ({periodTitle})</p>
          <p className="mt-1 text-xl font-semibold tabular">{stats.total}</p>
        </Card>
        <Card>
          <p className="text-xs text-slate-500">Offene abrechenbare Termine</p>
          <p className="mt-1 text-xl font-semibold tabular">
            {stats.unbilledCount} <span className="text-sm font-normal text-slate-500">({formatEuro(stats.unbilledSum.toFixed(2))})</span>
          </p>
        </Card>
        <Card>
          <p className="text-xs text-slate-500">Bereits abgerechnet</p>
          <p className="mt-1 text-xl font-semibold tabular text-emerald-600 dark:text-emerald-400">{stats.billedCount}</p>
        </Card>
      </div>

      <Card className="mb-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <Button onClick={() => step(-1)} aria-label="Zurück">←</Button>
            <Button onClick={() => setCursor(new Date())}>Heute</Button>
            <Button onClick={() => step(1)} aria-label="Weiter">→</Button>
            <span className="ml-1 text-sm font-semibold">{periodTitle}</span>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Select aria-label="Kundenfilter" className="!w-44" value={filterCustomer} onChange={(e) => setFilterCustomer(e.target.value)}>
              <option value="">Alle Kunden</option>
              {customers.map((c) => <option key={c.id} value={c.id}>{c.display_name}</option>)}
            </Select>
            {branches.length > 0 && (
              <Select aria-label="Niederlassung" className="!w-44" value={filterBranch} onChange={(e) => setFilterBranch(e.target.value)}>
                <option value="">Alle Niederlassungen</option>
                {branches.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
              </Select>
            )}
            <label className="flex items-center gap-1.5 text-xs text-slate-600 dark:text-slate-400">
              <input type="checkbox" checked={onlyUnbilled} onChange={(e) => setOnlyUnbilled(e.target.checked)} />
              Nur unabgerechnet
            </label>
            <Tabs
              value={view}
              onChange={(v) => setView(v as ViewMode)}
              items={[
                { value: "month", label: "Monat" },
                { value: "week", label: "Woche" },
                { value: "list", label: "Liste" },
              ]}
            />
          </div>
        </div>
      </Card>

      {view === "month" && (
        <Card className="!p-0 overflow-hidden">
          <div className="grid grid-cols-7 border-b border-slate-200 bg-slate-50 text-center text-xs font-medium text-slate-500 dark:border-slate-800 dark:bg-slate-900/60">
            {WEEKDAYS.map((w) => <div key={w} className="py-2">{w}</div>)}
          </div>
          <div className="grid grid-cols-7 divide-x divide-y divide-slate-200 dark:divide-slate-800">
            {range.days.map((day) => {
              const dStr = isoOf(day);
              const inMonth = day.getMonth() === cursor.getMonth();
              const isToday = dStr === todayStr;
              const dayAppts = byDay.get(dStr) ?? [];
              return (
                <div
                  key={dStr}
                  className={`min-h-[112px] p-1.5 ${inMonth ? "" : "bg-slate-50/70 text-slate-400 dark:bg-slate-950/40"}`}
                >
                  <div className="mb-1 flex items-center justify-between">
                    <span
                      className={`inline-flex size-6 items-center justify-center rounded-full text-xs tabular ${
                        isToday ? "bg-brand-600 font-semibold text-white" : "font-medium"
                      }`}
                    >
                      {day.getDate()}
                    </span>
                    <button
                      type="button"
                      title="Termin an diesem Tag anlegen"
                      onClick={() => { setError(null); setForm(emptyForm(dStr)); }}
                      className="rounded px-1 text-xs text-slate-400 hover:bg-slate-200/70 hover:text-slate-700 dark:hover:bg-slate-800"
                    >
                      +
                    </button>
                  </div>
                  <div className="space-y-1">
                    {dayAppts.map((a) => (
                      <button
                        key={a.id}
                        type="button"
                        onClick={() => { setError(null); setForm(toForm(a)); }}
                        style={{ borderLeftColor: a.color || "#2563eb" }}
                        className={`block w-full truncate rounded border-l-[3px] bg-slate-100/90 px-1.5 py-0.5 text-left text-[11px] hover:bg-slate-200/80 dark:bg-slate-800/80 dark:hover:bg-slate-800 ${
                          a.status === "cancelled" ? "line-through opacity-50" : ""
                        }`}
                      >
                        <span className="font-medium tabular">{localTimePart(a.starts_at)}</span>{" "}
                        <span>{a.title}</span>
                        {a.customer_name && <span className="block truncate text-[10px] text-slate-500">{a.customer_name}</span>}
                        {a.invoice_id && <span className="text-[10px] font-medium text-emerald-600 dark:text-emerald-400">✓ Abgerechnet</span>}
                      </button>
                    ))}
                  </div>
                </div>
              );
            })}
          </div>
        </Card>
      )}

      {view === "week" && (
        <div className="grid gap-3 md:grid-cols-7">
          {range.days.map((day) => {
            const dStr = isoOf(day);
            const isToday = dStr === todayStr;
            const dayAppts = byDay.get(dStr) ?? [];
            return (
              <Card key={dStr} className="!p-3">
                <div className="mb-2 flex items-center justify-between border-b border-slate-200 pb-2 dark:border-slate-800">
                  <div>
                    <p className="text-xs text-slate-500">{WEEKDAYS[(day.getDay() + 6) % 7]}</p>
                    <p className={`text-sm font-semibold tabular ${isToday ? "text-brand-600 dark:text-brand-400" : ""}`}>
                      {day.getDate()}.{day.getMonth() + 1}.
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => { setError(null); setForm(emptyForm(dStr)); }}
                    className="rounded px-1.5 py-0.5 text-xs text-slate-400 hover:bg-slate-100 hover:text-slate-700 dark:hover:bg-slate-800"
                  >
                    +
                  </button>
                </div>
                <div className="space-y-2">
                  {dayAppts.length === 0 ? (
                    <p className="text-xs text-slate-400">Keine Termine</p>
                  ) : (
                    dayAppts.map((a) => (
                      <div
                        key={a.id}
                        style={{ borderLeftColor: a.color || "#2563eb" }}
                        className="cursor-pointer rounded-md border border-slate-200 border-l-[3px] p-2 text-xs hover:bg-slate-50 dark:border-slate-800 dark:hover:bg-slate-800/50"
                        onClick={() => { setError(null); setForm(toForm(a)); }}
                      >
                        <p className="font-medium tabular">{localTimePart(a.starts_at)}–{localTimePart(a.ends_at)}</p>
                        <p className="mt-0.5 font-semibold">{a.title}</p>
                        {a.customer_name && <p className="text-slate-500">{a.customer_name}</p>}
                        {a.items.length > 0 && (
                          <p className="mt-1 tabular text-slate-600 dark:text-slate-400">
                            {a.items.length} Pos. · {formatEuro(a.total_gross)}
                          </p>
                        )}
                        <div className="mt-1 flex flex-wrap gap-1">
                          <Badge tone={STATUS_META[a.status].tone}>{STATUS_META[a.status].label}</Badge>
                          {a.invoice_id && <Badge tone="green">Abgerechnet</Badge>}
                        </div>
                      </div>
                    ))
                  )}
                </div>
              </Card>
            );
          })}
        </div>
      )}

      {view === "list" && (
        <Card>
          {selectedIds.size > 0 && (
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-lg bg-brand-50 px-3 py-2 text-sm dark:bg-brand-950/40">
              <span>{selectedIds.size} Termin(e) ausgewählt (gleicher Kunde für Sammelrechnung)</span>
              <div className="flex gap-2">
                <Button onClick={() => setSelectedIds(new Set())}>Auswahl leeren</Button>
                <Button variant="primary" disabled={busy} onClick={billSelected}>
                  Sammelrechnung erstellen ({selectedIds.size})
                </Button>
              </div>
            </div>
          )}
          {appointments.length === 0 ? (
            <Empty>Keine Termine in diesem Zeitraum.</Empty>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full min-w-[760px] text-sm">
                <thead className="border-b border-slate-200 text-left text-xs text-slate-500 dark:border-slate-800">
                  <tr>
                    <th className="w-8 pb-2" />
                    <th className="pb-2 font-medium">Datum & Zeit</th>
                    <th className="pb-2 font-medium">Termin & Leistungen</th>
                    <th className="pb-2 font-medium">Kunde</th>
                    <th className="pb-2 font-medium">Status</th>
                    <th className="pb-2 text-right font-medium">Betrag</th>
                    <th className="pb-2 text-right font-medium">Aktion</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                  {appointments.map((a) => {
                    const billable = Boolean(a.customer_id && a.items.length > 0 && !a.invoice_id && a.status !== "cancelled");
                    return (
                      <tr key={a.id}>
                        <td className="py-2">
                          {billable && (
                            <input
                              type="checkbox"
                              aria-label={`Termin ${a.title} auswählen`}
                              checked={selectedIds.has(a.id)}
                              onChange={(e) => {
                                setSelectedIds((prev) => {
                                  const next = new Set(prev);
                                  if (e.target.checked) next.add(a.id);
                                  else next.delete(a.id);
                                  return next;
                                });
                              }}
                            />
                          )}
                        </td>
                        <td className="py-2 whitespace-nowrap tabular">
                          <span className="font-medium">{new Date(a.starts_at).toLocaleDateString("de-DE")}</span>
                          <span className="block text-xs text-slate-500">
                            {localTimePart(a.starts_at)} – {localTimePart(a.ends_at)}
                          </span>
                        </td>
                        <td className="py-2">
                          <button type="button" onClick={() => { setError(null); setForm(toForm(a)); }} className="text-left font-medium hover:underline">
                            {a.title}
                          </button>
                          {a.branch_name && <span className="ml-2 text-xs text-slate-500">· {a.branch_name}</span>}
                          {a.items.length > 0 && (
                            <p className="text-xs text-slate-500">
                              {a.items.map((x) => `${toGerman(x.quantity)} ${unitLabel(x.unit_code)} ${x.description}`).join(" · ")}
                            </p>
                          )}
                        </td>
                        <td className="py-2">{a.customer_name ?? <span className="text-slate-400">–</span>}</td>
                        <td className="py-2">
                          <Badge tone={STATUS_META[a.status].tone}>{STATUS_META[a.status].label}</Badge>
                        </td>
                        <td className="py-2 text-right tabular">
                          {a.items.length > 0 ? formatEuro(a.total_gross) : <span className="text-slate-400">–</span>}
                        </td>
                        <td className="py-2 text-right whitespace-nowrap">
                          {a.invoice_id ? (
                            <Link href={`/rechnungen/${a.invoice_id}`} className="text-xs font-medium text-emerald-700 hover:underline dark:text-emerald-400">
                              {a.invoice_number ? `Rechnung ${a.invoice_number}` : "Rechnungsentwurf →"}
                            </Link>
                          ) : billable ? (
                            <Button className="!h-7 !text-xs" variant="primary" disabled={busy} onClick={() => void billSingle(a)}>
                              Rechnung erstellen
                            </Button>
                          ) : (
                            <Button className="!h-7 !text-xs" onClick={() => { setError(null); setForm(toForm(a)); }}>
                              Bearbeiten
                            </Button>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      )}

      <Drawer
        open={!!form}
        onClose={() => { setForm(null); setError(null); }}
        size="xl"
        title={form?.id ? "Termin bearbeiten" : "Neuer Termin"}
        subtitle="Kunde sowie Dienstleistungen & Produkte direkt zuordnen – danach per Klick als Rechnung abrechnen."
        footer={
          form && (
            <div className="flex w-full flex-wrap items-center justify-between gap-2">
              <div className="flex gap-2">
                {form.id && !form.invoice_id && (
                  <Button variant="danger" disabled={busy} onClick={() => void removeAppointment(form.id!)}>
                    Löschen
                  </Button>
                )}
                {form.invoice_id ? (
                  <Link
                    href={`/rechnungen/${form.invoice_id}`}
                    className="inline-flex h-9 items-center rounded-lg bg-emerald-600 px-3 text-sm font-medium text-white hover:bg-emerald-700"
                  >
                    {form.invoice_number ? `Rechnung ${form.invoice_number} öffnen →` : "Rechnungsentwurf öffnen →"}
                  </Link>
                ) : (
                  form.id && form.customer_id && form.items.length > 0 && form.status !== "cancelled" && (
                    <Button variant="primary" disabled={busy} onClick={() => void billSingle(form)}>
                      Rechnung erstellen →
                    </Button>
                  )
                )}
              </div>
              <div className="flex gap-2">
                <Button onClick={() => { setForm(null); setError(null); }}>Abbrechen</Button>
                <Button type="submit" form="appointment-form" variant="primary" disabled={busy}>
                  {busy ? "Speichere …" : "Speichern"}
                </Button>
              </div>
            </div>
          )
        }
      >
        {form && (
          <form id="appointment-form" onSubmit={saveForm} className="space-y-5">
            {isLockedBilled && (
              <Alert kind="info">
                Dieser Termin wurde bereits abgerechnet. Kunde und Positionen sind daher gesperrt (Änderungen an der Rechnung direkt im Rechnungsentwurf vornehmen).
              </Alert>
            )}
            <div className="grid gap-4 sm:grid-cols-2">
              <Field label="Titel / Betreff" className="sm:col-span-2">
                <Input required placeholder="z. B. Beratungstermin, Wartung vor Ort, Haarschnitt" value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} />
              </Field>
              <Field label="Kunde" hint="Erforderlich für direkte Rechnungsstellung">
                <Select disabled={isLockedBilled} value={form.customer_id} onChange={(e) => handleCustomerChange(e.target.value)}>
                  <option value="">– kein Kunde (interner Termin) –</option>
                  {customers.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.display_name} ({c.number}, {c.customer_type === "b2b" ? "Firma" : "Privat"})
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="Status">
                <Select value={form.status} onChange={(e) => setForm({ ...form, status: e.target.value as Status })}>
                  <option value="scheduled">Geplant</option>
                  <option value="confirmed">Bestätigt</option>
                  <option value="completed">Abgeschlossen</option>
                  <option value="cancelled" disabled={isLockedBilled}>Abgesagt</option>
                </Select>
              </Field>
              <Field label="Datum">
                <Input type="date" required value={form.date} onChange={(e) => setForm({ ...form, date: e.target.value })} />
              </Field>
              <div className="grid grid-cols-2 gap-2">
                <Field label="Von">
                  <Input type="time" required value={form.start_time} onChange={(e) => setForm({ ...form, start_time: e.target.value })} />
                </Field>
                <Field label="Bis">
                  <Input type="time" required value={form.end_time} onChange={(e) => setForm({ ...form, end_time: e.target.value })} />
                </Field>
              </div>
              {branches.length > 0 && (
                <Field label="Niederlassung (optional)">
                  <Select value={form.branch_id} onChange={(e) => setForm({ ...form, branch_id: e.target.value })}>
                    <option value="">– keine / allgemein –</option>
                    {branches.map((b) => <option key={b.id} value={b.id}>{b.name} ({b.code})</option>)}
                  </Select>
                </Field>
              )}
              <Field label="Bearbeiter / Mitarbeiter (optional)">
                <Input placeholder="z. B. Anna Muster" value={form.assignee_name} onChange={(e) => setForm({ ...form, assignee_name: e.target.value })} />
              </Field>
              <Field label="Ort / Raum (optional)">
                <Input placeholder="z. B. Praxis Raum 2 oder Online" value={form.location} onChange={(e) => setForm({ ...form, location: e.target.value })} />
              </Field>
              <Field label="Farbe im Kalender">
                <div className="flex items-center gap-2 pt-1">
                  {COLORS.map((c) => (
                    <button
                      key={c}
                      type="button"
                      aria-label={`Farbe ${c}`}
                      onClick={() => setForm({ ...form, color: c })}
                      style={{ backgroundColor: c }}
                      className={`size-6 rounded-full ${form.color === c ? "ring-2 ring-slate-900 ring-offset-2 dark:ring-white" : ""}`}
                    />
                  ))}
                </div>
              </Field>
            </div>

            <div className="rounded-lg border border-slate-200 p-4 dark:border-slate-800">
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 className="text-sm font-medium">Dienstleistungen & Produkte</h3>
                  <p className="text-xs text-slate-500">
                    {smallBusiness
                      ? "Kleinunternehmerregelung (§ 19 UStG): alle Leistungen automatisch mit 0 % USt."
                      : formCustomer
                        ? formPriceMode === "gross"
                          ? "Privatkunde: Preise brutto (inkl. USt)."
                          : "Firmenkunde: Preise netto."
                        : "Werden beim Erstellen der Rechnung 1:1 als Rechnungspositionen übernommen."}
                  </p>
                </div>
                {!isLockedBilled && (
                  <div className="flex flex-wrap gap-2">
                    <select
                      aria-label="Produkt aus Katalog hinzufügen"
                      className={`${inputClass} !w-56`}
                      value=""
                      onChange={(e) => addProductToForm(e.target.value)}
                    >
                      <option value="">+ Produkt / Leistung …</option>
                      {products.map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.name} ({formatEuro(p.price)})
                        </option>
                      ))}
                    </select>
                    <Button onClick={addFreeItemToForm}>+ Freie Position</Button>
                  </div>
                )}
              </div>

              {form.items.length === 0 ? (
                <p className="text-xs text-slate-400">Noch keine Dienstleistungen oder Produkte zugeordnet.</p>
              ) : (
                <div className="space-y-2">
                  {form.items.map((it) => (
                    <div key={it.key} className="grid grid-cols-12 items-center gap-2">
                      <Input
                        aria-label="Bezeichnung"
                        required
                        disabled={isLockedBilled}
                        placeholder="Leistung / Produkt"
                        className="col-span-4"
                        value={it.description}
                        onChange={(e) =>
                          setForm({
                            ...form,
                            items: form.items.map((r) => (r.key === it.key ? { ...r, description: e.target.value } : r)),
                          })
                        }
                      />
                      <Input
                        aria-label="Menge"
                        required
                        disabled={isLockedBilled}
                        inputMode="decimal"
                        className="col-span-2 text-right tabular"
                        value={it.quantity}
                        onChange={(e) =>
                          setForm({
                            ...form,
                            items: form.items.map((r) => (r.key === it.key ? { ...r, quantity: e.target.value } : r)),
                          })
                        }
                      />
                      <Select
                        aria-label="Einheit"
                        disabled={isLockedBilled}
                        className="col-span-2"
                        value={it.unit_code}
                        onChange={(e) =>
                          setForm({
                            ...form,
                            items: form.items.map((r) => (r.key === it.key ? { ...r, unit_code: e.target.value } : r)),
                          })
                        }
                      >
                        {UNITS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                      </Select>
                      <Input
                        aria-label="Preis"
                        required
                        disabled={isLockedBilled}
                        inputMode="decimal"
                        placeholder="0,00"
                        className="col-span-2 text-right tabular"
                        value={it.unit_price}
                        onChange={(e) =>
                          setForm({
                            ...form,
                            items: form.items.map((r) => (r.key === it.key ? { ...r, unit_price: e.target.value } : r)),
                          })
                        }
                      />
                      {smallBusiness ? (
                        <span className="col-span-1 text-center text-[11px] text-slate-500">0 %</span>
                      ) : (
                        <Select
                          aria-label="USt"
                          disabled={isLockedBilled}
                          className="col-span-1 !px-1 text-xs"
                          value={it.tax_case}
                          onChange={(e) =>
                            setForm({
                              ...form,
                              items: form.items.map((r) => (r.key === it.key ? { ...r, tax_case: e.target.value } : r)),
                            })
                          }
                        >
                          {TAX_CASES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
                        </Select>
                      )}
                      {!isLockedBilled && (
                        <button
                          type="button"
                          aria-label="Position entfernen"
                          onClick={() => setForm({ ...form, items: form.items.filter((r) => r.key !== it.key) })}
                          className="col-span-1 text-slate-400 hover:text-red-600"
                        >
                          ✕
                        </button>
                      )}
                    </div>
                  ))}
                  <div className="flex justify-end pt-2 text-sm font-semibold tabular">
                    Zwischensumme ({smallBusiness ? "§ 19 UStG" : formPriceMode === "gross" ? "brutto" : "netto"}): {formatEuro(formTotalEstimate.toFixed(2))}
                  </div>
                </div>
              )}
            </div>

            <Field label="Notizen (optional)">
              <Textarea rows={3} value={form.notes} onChange={(e) => setForm({ ...form, notes: e.target.value })} />
            </Field>
            {error && <Alert>{error}</Alert>}
          </form>
        )}
      </Drawer>
    </>
  );
}
