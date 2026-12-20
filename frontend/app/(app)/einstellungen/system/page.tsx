"use client";

import Link from "next/link";
import { DocumensoPanel } from "@/components/DocumensoPanel";
import { useCallback, useEffect, useState } from "react";
import { useFeedback } from "@/components/Feedback";
import { Alert, Badge, Button, Card, CardHeader, Empty, Field, Input, PageHeader, PageSkeleton, Select, Table, Tabs } from "@/components/ui";
import { todayBerlin } from "@/lib/dates";
import { api, formatDate, HttpError } from "@/lib/http";

interface F { key: string; group: string; label: string; kind: "text" | "secret" | "bool" | "int" | "select"; options: string[]; hint: string; value: unknown; source: "app" | "env" }
interface Key { id: string; name: string; prefix: string; role: string; created_by: string; created_at: string; last_used_at: string | null; revoked_at: string | null; expires_at: string | null }
interface Hook { id: string; url: string; description: string | null; events: string[]; active: boolean; failed: number; last_delivery: string | null }
interface Delivery { id: string; endpoint_id: string; event: string; status: string; attempts: number; response_code: number | null; last_error: string | null; created_at: string }
interface UpdateStatus {
  current_version: string;
  current_sha: string | null;
  repo: string;
  branch: string;
  auto_update_enabled: boolean;
  updater_ready: boolean;
  requested: boolean;
  running: boolean;
  update_available: boolean;
  last_check: {
    checked_at: string;
    remote_version: string;
    remote_sha: string | null;
    commit_message: string | null;
    commit_date: string | null;
    commit_url: string;
    release_tag: string | null;
    release_url: string;
    release_notes: string | null;
  } | null;
  last_run: {
    state: "running" | "ok" | "error";
    step: string;
    started_at: string;
    finished_at: string | null;
    error: string | null;
    log: string | null;
    version?: string;
    sha?: string;
  } | null;
}
interface Sys {
  version: string;
  env: string;
  update_command: string;
  restore_command: string;
  update: UpdateStatus;
  backups: { available: boolean; service_running?: boolean; files: { kind: string; name: string; size: number; created: string; verified: boolean }[]; last_success: string | null; last_failure: string | null; requested: boolean };
}
interface McpStatus {
  enabled: boolean;
  allow_drafts: boolean;
  endpoint: string;
  protocol_version: string;
  active_modules: number;
  total_modules: number;
  modules: { key: string; label: string; description: string; enabled: boolean; active: boolean; sensitive: boolean; tools: { name: string; description: string; write_draft: boolean }[] }[];
}
interface ElsterStatus { eric_installed: boolean; hersteller_id: boolean; certificate: boolean; test_mode: boolean; state: string }

const GROUPS: Record<string, string> = {
  mail: "E-Mail", login: "Anmeldung", tax: "Steuern & ELSTER", einvoice: "E-Rechnung (Peppol)",
  signature: "Qualifizierte Signatur", ai: "KI & MCP-Server", bank: "Banking & FINTS/Connect",
  payroll: "Lohn & SV-Werte", updates: "GitHub-Updates", design: "PDF-Design",
};
const mb = (b: number) => `${(b / 1024 / 1024).toFixed(1)} MB`;

export default function SystemPage() {
  const [tab, setTab] = useState<"settings" | "currencies" | "api" | "webhooks" | "system">("settings");
  const [initialGroup, setInitialGroup] = useState<string>("mail");
  useEffect(() => {
    const p = new URLSearchParams(window.location.search);
    const t = p.get("tab");
    if (t === "settings" || t === "currencies" || t === "api" || t === "webhooks" || t === "system") setTab(t);
    const g = p.get("group");
    if (g && g in GROUPS) {
      setTab("settings");
      setInitialGroup(g);
    }
  }, []);
  return (
    <>
      <PageHeader title="System & Integrationen" eyebrow="System" description="Einstellungen ohne .env-Bearbeitung (sofort im laufenden Betrieb aktiv), feste MCP-Module, Subsembly FINTS/Connect, REST-API, Webhooks sowie GitHub-Updates & Datensicherung." />
      <div className="mb-4"><Tabs value={tab} onChange={setTab} items={[{ value: "settings", label: "Einstellungen" }, { value: "currencies", label: "Währungen" }, { value: "api", label: "API-Schlüssel" }, { value: "webhooks", label: "Webhooks" }, { value: "system", label: "Version & Sicherung" }]} /></div>
      {tab === "settings" && <div className="space-y-6"><DocumensoPanel /><Settings initialGroup={initialGroup} /></div>}
      {tab === "currencies" && <Currencies />}
      {tab === "api" && <ApiKeys />}
      {tab === "webhooks" && <Webhooks />}
      {tab === "system" && <SystemInfo />}
    </>
  );
}

function Settings({ initialGroup }: { initialGroup: string }) {
  const [data, setData] = useState<{ fields: F[]; redirect_uris: Record<string, string> } | null>(null);
  const [mcp, setMcp] = useState<McpStatus | null>(null);
  const [elster, setElster] = useState<ElsterStatus | null>(null);
  const [group, setGroup] = useState(initialGroup);
  const [draft, setDraft] = useState<Record<string, unknown>>({});
  const [busy, setBusy] = useState(false);
  const { toast } = useFeedback();
  useEffect(() => { setGroup(initialGroup); }, [initialGroup]);
  const load = useCallback(() => {
    void api<{ fields: F[]; redirect_uris: Record<string, string> }>("GET", "/api/admin/settings").then((d) => { setData(d); setDraft({}); });
    void api<McpStatus>("GET", "/api/mcp/status").then(setMcp).catch(() => undefined);
    void api<ElsterStatus>("GET", "/api/elster/status").then(setElster).catch(() => undefined);
  }, []);
  useEffect(load, [load]);
  const designValue = (k: string): string => String((k in draft ? draft[k] : data?.fields.find((x) => x.key === k)?.value) ?? "");
  const designParams = (over: Record<string, string> = {}) => new URLSearchParams({
    design: designValue("pdf_design"), accent: designValue("pdf_accent"), font: designValue("pdf_font"), font_size: designValue("pdf_font_size"),
    logo_pos: designValue("pdf_logo_position"), logo_size: designValue("pdf_logo_size"), zebra: designValue("pdf_zebra") || "false",
    pay_box: designValue("pdf_pay_box") || "true", girocode: designValue("pdf_girocode") || "true", footer_note: designValue("pdf_footer_note"), ...over,
  }).toString();
  const designQuery = designParams();
  const [previewHtml, setPreviewHtml] = useState("");
  const [thumbs, setThumbs] = useState<Record<string, string>>({});
  const layouts = data?.fields.find((x) => x.key === "pdf_design")?.options ?? [];
  const thumbKey = `${designValue("pdf_accent")}|${designValue("pdf_font")}|${designValue("pdf_font_size")}`;
  useEffect(() => {
    if (group !== "design" || !data) return;
    const t = setTimeout(() => {
      void api<{ html: string }>("GET", `/api/company-profile/design-preview-html?${designQuery}`).then((r) => setPreviewHtml(r.html)).catch(() => undefined);
    }, 350);
    return () => clearTimeout(t);
  }, [group, designQuery, data === null]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (group !== "design" || layouts.length === 0) return;
    const t = setTimeout(() => {
      layouts.forEach((l) => {
        const q = new URLSearchParams({ design: l, accent: designValue("pdf_accent"), font: designValue("pdf_font"), font_size: designValue("pdf_font_size"), sample: "true" });
        void api<{ html: string }>("GET", `/api/company-profile/design-preview-html?${q.toString()}`).then((r) => setThumbs((p) => ({ ...p, [l]: r.html }))).catch(() => undefined);
      });
    }, 500);
    return () => clearTimeout(t);
  }, [group, thumbKey, layouts.length]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!data) return <PageSkeleton stats={0} />;
  const fields = data.fields.filter((f) => f.group === group && !(group === "design" && f.key === "pdf_design"));
  const value = (f: F) => (f.key in draft ? draft[f.key] : f.kind === "secret" ? "" : f.value ?? "");
  const save = async () => {
    setBusy(true);
    try { await api("PUT", "/api/admin/settings", { changes: draft }); toast("Einstellungen gespeichert und sofort im laufenden Betrieb aktiv."); load(); }
    catch (e) { toast(e instanceof HttpError ? e.message : "Speichern fehlgeschlagen", "error"); } finally { setBusy(false); }
  };
  const testMail = async () => {
    try { const r = await api<{ to: string }>("POST", "/api/mail/test"); toast(`Testmail an ${r.to} gesendet.`); } catch (e) { toast(e instanceof HttpError ? e.message : "Versand fehlgeschlagen", "error"); }
  };
  const mcpSnippet = mcp ? JSON.stringify({
    mcpServers: {
      openemployed: {
        url: mcp.endpoint,
        headers: { Authorization: "Bearer <DEIN_OPENEMPLOYED_API_SCHLUESSEL>" },
      },
    },
  }, null, 2) : "";
  return (
    <Card>
      <div className="mb-5 flex flex-wrap gap-1.5">
        {Object.entries(GROUPS).map(([k, l]) => <button key={k} type="button" onClick={() => setGroup(k)} className={`rounded-full px-3 py-1 text-xs font-medium ${group === k ? "bg-slate-900 text-white dark:bg-white dark:text-slate-900" : "bg-slate-100 text-slate-600 hover:bg-slate-200 dark:bg-white/5 dark:text-slate-300"}`}>{l}</button>)}
      </div>
      {group === "login" && <div className="mb-4"><Alert kind="info">Weiterleitungs-URIs für die App-Registrierung: Microsoft <code className="break-all">{data.redirect_uris.microsoft}</code> · OIDC <code className="break-all">{data.redirect_uris.oidc}</code></Alert></div>}
      {group === "tax" && elster && (
        <div className="mb-4">
          <Alert kind="info">
            <strong>ELSTER-Status (sofort live):</strong>{" "}
            Hersteller-ID {elster.hersteller_id ? "✓ gesetzt" : "fehlt"} · ERiC {elster.eric_installed ? "✓ installiert" : "fehlt"} · Zertifikat {elster.certificate ? "✓ vorhanden" : "fehlt"} · Modus: {elster.test_mode ? "Testmodus" : "Produktiv"}.
            Änderungen an der ELSTER-Hersteller-ID greifen sofort ohne Neustart.
          </Alert>
        </div>
      )}
      {group === "bank" && (
        <div className="mb-4">
          <Alert kind="info">
            <strong>Subsembly FINTS/Connect &amp; FinTS-Produkt-ID:</strong> Registrierungstoken im{" "}
            <a href="https://subsembly.com/shop/" target="_blank" rel="noopener noreferrer" className="font-medium underline">Subsembly Store</a> erwerben, Banken (N26, Revolut, Qonto, PayPal, ING, DKB u. v. m.) unter{" "}
            <a href="https://fintsconnect.com/" target="_blank" rel="noopener noreferrer" className="font-medium underline">fintsconnect.com</a> verbinden und hier FinTS-Produkt-ID, Benutzerkennung &amp; Token eintragen. BLZ <code>92020000</code> und <code>https://banksapi.io/fints</code> sind automatisch hinterlegt und sofort im laufenden Betrieb aktiv.
          </Alert>
        </div>
      )}
      {group === "ai" && (
        <div className="mb-4 space-y-3">
          <Alert kind="info">
            <strong>Feste MCP-Module statt Ollama:</strong> Schalte genau die Bereiche ein, auf die externe KI-Clients (Claude, Cursor, Antigravity, n8n …) per <code>POST /api/mcp</code> zugreifen dürfen. GoBD-Festschreibung, Storno, Lohnfreigabe und SEPA bleiben technisch immer gesperrt. Authentifizierung über einen Schlüssel im Tab <strong>API-Schlüssel</strong>.
          </Alert>
        </div>
      )}
      {group === "design" && (
        <div className="mb-5">
          <p className="mb-2 text-sm font-medium text-slate-700 dark:text-slate-200">Layout wählen</p>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            {layouts.map((l) => {
              const active = designValue("pdf_design") === l;
              return (
                <button key={l} type="button" onClick={() => setDraft({ ...draft, pdf_design: l })}
                  className={`overflow-hidden rounded-lg border text-left transition ${active ? "border-slate-900 ring-2 ring-slate-900 dark:border-white dark:ring-white" : "border-slate-200 hover:border-slate-400 dark:border-white/10"}`}>
                  <div className="pointer-events-none relative overflow-hidden bg-slate-200" style={{ height: 1123 * 0.2, width: "100%" }}>
                    <iframe title={`Layout ${l}`} sandbox="" srcDoc={thumbs[l] ?? ""} tabIndex={-1} style={{ width: 794, height: 1123, border: 0, transform: "scale(0.2)", transformOrigin: "0 0", position: "absolute", left: "50%", marginLeft: -794 * 0.1 }} />
                  </div>
                  <div className="px-2 py-1.5 text-xs font-medium capitalize">{l}{active ? " ✓" : ""}</div>
                </button>
              );
            })}
          </div>
        </div>
      )}
      <div className="grid gap-4 sm:grid-cols-2">
        {fields.map((f) => (
          <Field key={f.key} label={f.label} hint={[f.hint, f.source === "app" ? "in der App gesetzt" : "aus .env"].filter(Boolean).join(" · ")}>
            {f.kind === "bool" ? (
              <label className="flex h-9 items-center gap-2 text-sm"><input type="checkbox" checked={Boolean(value(f))} onChange={(e) => setDraft({ ...draft, [f.key]: e.target.checked })} />aktiv</label>
            ) : f.kind === "select" ? (
              <Select value={String(value(f))} onChange={(e) => setDraft({ ...draft, [f.key]: e.target.value })}>{f.options.map((o) => <option key={o}>{o}</option>)}</Select>
            ) : (
              <Input type={f.kind === "secret" ? "password" : f.kind === "int" ? "number" : "text"} autoComplete="off" placeholder={f.kind === "secret" ? (f.value ? "•••••••• (gesetzt – leer lassen = unverändert)" : "nicht gesetzt") : ""}
                value={String(value(f))} onChange={(e) => setDraft({ ...draft, [f.key]: f.kind === "int" ? Number(e.target.value) : e.target.value })} />
            )}
          </Field>
        ))}
      </div>
      {group === "design" && (
        <div className="mt-5">
          <p className="mb-2 text-xs text-slate-500">Vorschau mit Ihrem Logo und Ihren Firmendaten (Beispielkunde und -positionen) – aktualisiert sich bei jeder Änderung. Gespeichert wird erst mit „Speichern“.</p>
          <div className="overflow-hidden rounded-lg border border-slate-200 dark:border-white/10" style={{ width: 794 * 0.7, height: 1123 * 0.7, maxWidth: "100%" }}>
            <iframe title="Design-Vorschau" sandbox="" srcDoc={previewHtml} style={{ width: 794, height: 1123, border: 0, transform: "scale(0.7)", transformOrigin: "0 0", background: "#e2e8f0" }} />
          </div>
        </div>
      )}
      <div className="mt-5 flex flex-wrap justify-end gap-2">
        {group === "mail" && <Button onClick={() => void testMail()}>Testmail an mich</Button>}
        {group === "design" && <Button onClick={() => window.open(`/api/company-profile/design-preview?${designQuery}`, "_blank", "noopener")}>Als PDF öffnen</Button>}
        <Button variant="primary" disabled={busy || Object.keys(draft).length === 0} onClick={() => void save()}>Speichern</Button>
      </div>
      {group === "ai" && mcp && (
        <div className="mt-6 space-y-4 border-t border-slate-100 pt-5 dark:border-white/5">
          <div className="rounded-xl border border-brand-200 bg-brand-50/60 p-4 dark:border-brand-500/30 dark:bg-brand-500/10">
            <h3 className="text-sm font-semibold">Mit Claude verbinden (benutzerdefinierter Konnektor)</h3>
            <p className="mt-1 text-xs text-slate-600 dark:text-slate-300">
              Kein Schlüssel nötig: Claude meldet dich über die Anmeldung von OpenEmployed an und bekommt nur die Rechte deiner Rolle.
            </p>
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <code className="min-w-0 flex-1 break-all rounded-lg bg-white px-3 py-2 font-mono text-xs text-slate-900 dark:bg-slate-900 dark:text-slate-100">{mcp.endpoint}</code>
              <Button
                variant="primary"
                onClick={() => {
                  void navigator.clipboard.writeText(mcp.endpoint).then(
                    () => toast("Adresse kopiert – jetzt in Claude einfügen."),
                    () => toast("Kopieren nicht möglich – bitte die Adresse markieren und kopieren.", "error"),
                  );
                }}
              >
                Adresse kopieren
              </Button>
            </div>
            <ol className="mt-3 list-decimal space-y-1 pl-5 text-xs text-slate-600 dark:text-slate-300">
              <li>In Claude: <strong>Einstellungen → Konnektoren → Benutzerdefinierten Konnektor hinzufügen</strong>.</li>
              <li>Name <strong>OpenEmployed</strong> eintragen und die Adresse oben als URL einfügen (Erweiterte Einstellungen leer lassen).</li>
              <li><strong>Hinzufügen → Verbinden</strong> klicken, bei OpenEmployed anmelden und den Zugriff erlauben.</li>
            </ol>
            {!mcp.enabled && (
              <p className="mt-3 text-xs font-medium text-amber-700 dark:text-amber-300">
                Der MCP-Server ist ausgeschaltet – oben „MCP-Server aktivieren“ einschalten und speichern, sonst lehnt Claude die Verbindung ab.
              </p>
            )}
            {mcp.enabled && !mcp.allow_drafts && (
              <p className="mt-3 text-xs text-slate-500">Zum Anlegen von Entwürfen, Belegen und Kontakten zusätzlich „Entwürfe anlegen erlauben“ einschalten.</p>
            )}
            {!mcp.endpoint.startsWith("https://") && (
              <p className="mt-3 text-xs font-medium text-amber-700 dark:text-amber-300">
                Claude erreicht nur öffentliche https-Adressen. Die Basis-Adresse der App (APP_ORIGIN) steht auf {mcp.endpoint.split("/api")[0]}.
              </p>
            )}
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold">Aktive MCP-Module ({mcp.active_modules} / {mcp.total_modules})</h3>
              <p className="text-xs text-slate-500">Endpunkt: <code className="font-mono">{mcp.endpoint}</code> · Protokoll {mcp.protocol_version}</p>
            </div>
            <Badge tone={mcp.enabled ? "green" : "slate"}>{mcp.enabled ? "MCP aktiv" : "MCP aus"}</Badge>
          </div>
          <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
            {mcp.modules.map((m) => (
              <div key={m.key} className="rounded-xl border border-slate-200/80 p-3 text-xs dark:border-white/10">
                <div className="flex items-center justify-between gap-2">
                  <strong className="text-slate-900 dark:text-white">{m.label}</strong>
                  <Badge tone={m.active ? "green" : "slate"}>{m.active ? "ein" : "aus"}</Badge>
                </div>
                <p className="mt-1 text-slate-500">{m.description}</p>
                <p className="mt-1.5 font-mono text-[11px] text-slate-400">{m.tools.map((t) => t.name).join(", ")}</p>
              </div>
            ))}
          </div>
          <div>
            <p className="mb-1.5 text-xs font-medium text-slate-600 dark:text-slate-300">Client-Konfiguration (z. B. Claude / Cursor / Antigravity / n8n):</p>
            <pre className="overflow-x-auto rounded-lg bg-slate-900 p-3 text-xs text-slate-100">{mcpSnippet}</pre>
          </div>
        </div>
      )}
    </Card>
  );
}

function ApiKeys() {
  const [keys, setKeys] = useState<Key[] | null>(null);
  const [form, setForm] = useState({ name: "", role: "advisor", days: "" });
  const [created, setCreated] = useState<string | null>(null);
  const { toast, confirm } = useFeedback();
  const load = useCallback(() => { void api<Key[]>("GET", "/api/admin/api-keys").then(setKeys); }, []);
  useEffect(load, [load]);
  const create = async () => {
    try { const r = await api<{ key: string }>("POST", "/api/admin/api-keys", { name: form.name, role: form.role, days: form.days ? Number(form.days) : null }); setCreated(r.key); setForm({ name: "", role: "advisor", days: "" }); load(); }
    catch (e) { toast(e instanceof HttpError ? e.message : "Fehlgeschlagen", "error"); }
  };
  return (
    <div className="grid gap-6">
      <Card>
        <CardHeader title="Neuer API-Schlüssel" description="REST-API unter /api/… mit Header „Authorization: Bearer sl_…“ – z. B. für n8n, Zapier, Make oder eigene Skripte. Dokumentation: /api/docs (lokal)." />
        <div className="flex flex-wrap items-end gap-3">
          <Field label="Name" className="w-56"><Input value={form.name} placeholder="z. B. n8n" onChange={(e) => setForm({ ...form, name: e.target.value })} /></Field>
          <Field label="Rechte" className="w-56"><Select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })}><option value="advisor">nur lesen</option><option value="accounting">lesen und schreiben</option></Select></Field>
          <Field label="Gültig (Tage)" className="w-32"><Input type="number" placeholder="unbegrenzt" value={form.days} onChange={(e) => setForm({ ...form, days: e.target.value })} /></Field>
          <Button variant="primary" disabled={!form.name} onClick={() => void create()}>Erzeugen</Button>
        </div>
        {created && <div className="mt-4"><Alert kind="warning">Schlüssel jetzt kopieren – er wird nicht noch einmal angezeigt: <code className="break-all font-mono">{created}</code></Alert></div>}
      </Card>
      <Card>{!keys || keys.length === 0 ? <Empty>Keine API-Schlüssel.</Empty> : (
        <Table head={<tr><th>Name</th><th>Schlüssel</th><th>Rechte</th><th>Zuletzt genutzt</th><th /></tr>}>
          {keys.map((k) => <tr key={k.id} className={k.revoked_at ? "opacity-50" : ""}>
            <td className="font-medium">{k.name}<span className="block text-xs font-normal text-slate-500">{k.created_by} · {formatDate(k.created_at)}</span></td>
            <td className="font-mono text-xs">sl_{k.prefix}_…</td><td>{k.role === "advisor" ? "lesen" : "lesen + schreiben"}</td>
            <td className="text-xs">{k.last_used_at ? formatDate(k.last_used_at) : "nie"}{k.expires_at ? ` · bis ${formatDate(k.expires_at)}` : ""}</td>
            <td className="text-right">{k.revoked_at ? <Badge>widerrufen</Badge> : <Button variant="ghost" className="!h-7 !text-xs" onClick={async () => { if (await confirm(`Schlüssel „${k.name}“ widerrufen?\n\nIntegrationen mit diesem Schlüssel funktionieren sofort nicht mehr.`)) { await api("DELETE", `/api/admin/api-keys/${k.id}`); load(); } }}>Widerrufen</Button>}</td>
          </tr>)}
        </Table>
      )}</Card>
    </div>
  );
}

function Webhooks() {
  const [data, setData] = useState<{ endpoints: Hook[]; deliveries: Delivery[]; events: Record<string, string> } | null>(null);
  const [form, setForm] = useState<{ url: string; events: string[] }>({ url: "", events: [] });
  const [secret, setSecret] = useState<string | null>(null);
  const { toast, confirm } = useFeedback();
  const load = useCallback(() => { void api<{ endpoints: Hook[]; deliveries: Delivery[]; events: Record<string, string> }>("GET", "/api/admin/webhooks").then(setData); }, []);
  useEffect(load, [load]);
  const act = async (fn: () => Promise<unknown>, msg: string) => { try { await fn(); toast(msg); load(); } catch (e) { toast(e instanceof HttpError ? e.message : "Fehlgeschlagen", "error"); } };
  if (!data) return <PageSkeleton stats={0} />;
  return (
    <div className="grid gap-6">
      <Card>
        <CardHeader title="Neuer Webhook" description="Bei jedem gewählten Ereignis sendet OpenEmployed ein signiertes JSON (Header X-OpenEmployed-Signature: t=…,v1=HMAC-SHA256) per POST." />
        <div className="grid gap-3">
          <Field label="Ziel-URL"><Input placeholder="https://n8n.firma.de/webhook/…" value={form.url} onChange={(e) => setForm({ ...form, url: e.target.value })} /></Field>
          <div className="grid gap-1.5 sm:grid-cols-2 lg:grid-cols-3">
            {Object.entries(data.events).map(([k, l]) => <label key={k} className="flex items-center gap-2 text-sm"><input type="checkbox" checked={form.events.includes(k)} onChange={(e) => setForm({ ...form, events: e.target.checked ? [...form.events, k] : form.events.filter((x) => x !== k) })} /><span>{l}<span className="block font-mono text-[11px] text-slate-500">{k}</span></span></label>)}
          </div>
          <div><Button variant="primary" disabled={!form.url || form.events.length === 0} onClick={() => void act(async () => { const r = await api<{ secret: string }>("POST", "/api/admin/webhooks", { url: form.url, events: form.events }); setSecret(r.secret); setForm({ url: "", events: [] }); }, "Webhook angelegt.")}>Anlegen</Button></div>
          {secret && <Alert kind="warning">Signatur-Geheimnis jetzt kopieren: <code className="break-all font-mono">{secret}</code></Alert>}
        </div>
      </Card>
      <Card>{data.endpoints.length === 0 ? <Empty>Keine Webhooks.</Empty> : (
        <Table head={<tr><th>Ziel</th><th>Ereignisse</th><th>Status</th><th /></tr>}>
          {data.endpoints.map((h) => <tr key={h.id}>
            <td className="max-w-[18rem] truncate font-mono text-xs">{h.url}</td>
            <td className="text-xs">{h.events.join(", ")}</td>
            <td>{h.active ? <Badge tone="green">aktiv</Badge> : <Badge>pausiert</Badge>}{h.failed > 0 && <Badge tone="red">{h.failed} fehlgeschlagen</Badge>}</td>
            <td className="whitespace-nowrap text-right">
              <Button variant="ghost" className="!h-7 !text-xs" onClick={() => void act(() => api("POST", `/api/admin/webhooks/${h.id}/test`), "Testereignis gesendet.")}>Test</Button>
              <Button variant="ghost" className="!h-7 !text-xs" onClick={() => void act(() => api("PUT", `/api/admin/webhooks/${h.id}`, { active: !h.active }), h.active ? "Pausiert." : "Aktiviert.")}>{h.active ? "Pausieren" : "Aktivieren"}</Button>
              <Button variant="ghost" className="!h-7 !text-xs" onClick={async () => { if (await confirm(`Webhook löschen?\n\n${h.url}`)) void act(() => api("DELETE", `/api/admin/webhooks/${h.id}`), "Gelöscht."); }}>Löschen</Button>
            </td>
          </tr>)}
        </Table>
      )}</Card>
      {data.deliveries.length > 0 && <Card>
        <CardHeader title="Letzte Zustellungen" />
        <Table head={<tr><th>Zeit</th><th>Ereignis</th><th>Status</th><th>Antwort</th></tr>}>
          {data.deliveries.map((d) => <tr key={d.id}><td className="text-xs tabular">{new Date(d.created_at).toLocaleString("de-DE")}</td><td className="font-mono text-xs">{d.event}</td>
            <td><Badge tone={d.status === "delivered" ? "green" : d.status === "failed" ? "red" : "amber"}>{d.status === "delivered" ? "zugestellt" : d.status === "failed" ? "fehlgeschlagen" : `offen (${d.attempts} Versuche)`}</Badge></td>
            <td className="max-w-[16rem] truncate text-xs text-slate-500">{d.response_code ?? ""} {d.last_error ?? ""}</td></tr>)}
        </Table>
      </Card>}
    </div>
  );
}

function SystemInfo() {
  const [sys, setSys] = useState<Sys | null>(null);
  const [checking, setChecking] = useState(false);
  const [applying, setApplying] = useState(false);
  const { toast, confirm } = useFeedback();
  const load = useCallback(() => { void api<Sys>("GET", "/api/admin/system").then(setSys).catch(() => undefined); }, []);
  useEffect(load, [load]);

  const u = sys?.update;
  const bReq = sys?.backups.requested;
  useEffect(() => {
    if (!u?.requested && !u?.running && !bReq) return;
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, [u?.requested, u?.running, bReq, load]);

  if (!sys) return <PageSkeleton stats={0} />;
  const b = sys.backups;
  const lc = sys.update.last_check;
  const lr = sys.update.last_run;

  const checkNow = async () => {
    setChecking(true);
    try {
      const next = await api<UpdateStatus>("POST", "/api/admin/system/update/check");
      setSys((prev) => (prev ? { ...prev, update: next } : prev));
      toast(next.update_available ? "Neue Version auf GitHub gefunden!" : "OpenEmployed ist auf dem neuesten Stand.");
    } catch (e) {
      toast(e instanceof HttpError ? e.message : "GitHub-Prüfung fehlgeschlagen", "error");
    } finally {
      setChecking(false);
    }
  };

  const applyNow = async () => {
    const ok = await confirm({
      title: "Update jetzt von GitHub durchführen?",
      confirmLabel: "Update starten",
      message: "OpenEmployed führt vollautomatisch nacheinander aus: 1. Datenbanksicherung → 2. GitHub-Pull → 3. Container-Neubau → 4. Datenbank-Migrationen. Während des Neustarts ist die Oberfläche kurz nicht erreichbar.",
    });
    if (!ok) return;
    setApplying(true);
    try {
      const next = await api<UpdateStatus>("POST", "/api/admin/system/update/apply");
      setSys((prev) => (prev ? { ...prev, update: next } : prev));
      toast("Update angefordert – Backup & Aktualisierung starten innerhalb von 15 Sekunden.");
    } catch (e) {
      toast(e instanceof HttpError ? e.message : "Update konnte nicht gestartet werden", "error");
    } finally {
      setApplying(false);
    }
  };

  const toggleAuto = async () => {
    try {
      const next = await api<UpdateStatus>("PUT", "/api/admin/system/update/auto", { enabled: !sys.update.auto_update_enabled });
      setSys((prev) => (prev ? { ...prev, update: next } : prev));
      toast(next.auto_update_enabled ? "Tägliches automatisches GitHub-Update aktiviert." : "Automatisches GitHub-Update deaktiviert.");
    } catch (e) {
      toast(e instanceof HttpError ? e.message : "Umschalten fehlgeschlagen", "error");
    }
  };

  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <Card>
        <CardHeader
          title={`OpenEmployed ${sys.version}`}
          description={`Umgebung: ${sys.env} · GitHub: ${sys.update.repo} (${sys.update.branch})${sys.update.current_sha ? ` · Commit ${sys.update.current_sha}` : ""}`}
          actions={
            <div className="flex flex-wrap gap-2">
              <Button disabled={checking || sys.update.running} onClick={() => void checkNow()}>
                {checking ? "Prüfe …" : "Auf GitHub prüfen"}
              </Button>
              <Button
                variant="primary"
                disabled={applying || sys.update.requested || sys.update.running || !sys.update.updater_ready || !sys.update.update_available}
                onClick={() => void applyNow()}
              >
                {sys.update.running ? "Update läuft …" : sys.update.requested ? "Startet …" : sys.update.update_available ? "Update jetzt durchführen" : "Kein Update verfügbar"}
              </Button>
            </div>
          }
        />

        <div className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200/80 bg-slate-50/70 p-3 dark:border-white/10 dark:bg-white/[0.03]">
          <div className="text-sm">
            <p className="font-medium">Täglich automatisch von GitHub prüfen &amp; aktualisieren</p>
            <p className="text-xs text-slate-500">Prüft täglich um 03:00 Uhr (nach dem Nacht-Backup) auf eine neue Version und spielt sie selbstständig ein.</p>
          </div>
          <button
            type="button"
            role="switch"
            aria-checked={sys.update.auto_update_enabled}
            onClick={() => void toggleAuto()}
            className={`relative h-6 w-11 shrink-0 rounded-full transition ${sys.update.auto_update_enabled ? "bg-brand-600" : "bg-slate-300 dark:bg-slate-700"}`}
          >
            <span className={`absolute top-0.5 size-5 rounded-full bg-white shadow transition ${sys.update.auto_update_enabled ? "left-[22px]" : "left-0.5"}`} />
          </button>
        </div>

        {!sys.update.updater_ready && (
          <div className="mb-3">
            <Alert kind="warning">
              Der Updater-Dienst (Container <code>updater</code>) meldet sich aktuell nicht – für 1-Klick- &amp; Auto-Updates bitte <code>docker compose up -d updater</code> starten. Alternativ funktioniert jederzeit <code>{sys.update_command}</code> auf dem Server.
            </Alert>
          </div>
        )}

        {sys.update.update_available && lc && (
          <div className="mb-3">
            <Alert kind="info">
              <strong>Neue Version auf GitHub verfügbar:</strong> {lc.remote_version}
              {lc.remote_sha ? ` (${lc.remote_sha})` : ""}
              {lc.commit_message ? ` – „${lc.commit_message}“` : ""}{" "}
              <a href={lc.commit_url} target="_blank" rel="noopener noreferrer" className="font-medium underline">Auf GitHub ansehen ↗</a>
            </Alert>
          </div>
        )}

        {lc && !sys.update.update_available && (
          <p className="mb-3 text-sm text-emerald-700 dark:text-emerald-300">
            ✓ Aktuell ({lc.remote_version}{lc.remote_sha ? ` · ${lc.remote_sha}` : ""}) · zuletzt geprüft {new Date(lc.checked_at).toLocaleString("de-DE")}
          </p>
        )}

        {lr && (
          <div className="mb-4 rounded-xl border border-slate-200 p-3 text-xs dark:border-white/10">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="font-medium">{lr.step}</span>
              <Badge tone={lr.state === "ok" ? "green" : lr.state === "error" ? "red" : "blue"}>
                {lr.state === "ok" ? "abgeschlossen" : lr.state === "error" ? "Fehler" : "läuft"}
              </Badge>
            </div>
            {lr.error && <p className="mt-1 text-red-600">{lr.error}</p>}
            {lr.log && (
              <details className="mt-2">
                <summary className="cursor-pointer text-slate-500">Update-Protokoll anzeigen</summary>
                <pre className="mt-1 max-h-48 overflow-auto rounded bg-slate-900 p-2 text-[11px] text-slate-100">{lr.log}</pre>
              </details>
            )}
          </div>
        )}

        <p className="mt-3 text-xs text-slate-500">Manuelles Update / Wiederherstellung auf der Kommandozeile:</p>
        <pre className="mt-1.5 overflow-x-auto rounded-lg bg-slate-900 px-3 py-2 text-xs text-slate-100">{sys.update_command}  # bzw. {sys.restore_command}</pre>
      </Card>
      <Card>
        <CardHeader title="Datensicherung" description="Täglich automatisch (30 tägliche, 12 monatliche, 10 jährliche), jede Sicherung wird geprüft und mit SHA-256 versehen."
          actions={<div className="flex items-center gap-2">
            {b.service_running !== undefined && <Badge tone={b.service_running ? "green" : "amber"}>{b.service_running ? "Sicherungsdienst aktiv" : "Sicherungsdienst aus"}</Badge>}
            <Button disabled={!b.available || b.requested} onClick={async () => { try { await api("POST", "/api/admin/system/backup"); toast("Sicherung angefordert – startet innerhalb von 10 Sekunden."); load(); } catch (e) { toast(e instanceof HttpError ? e.message : "Fehlgeschlagen", "error"); } }}>{b.requested ? "angefordert …" : "Jetzt sichern"}</Button>
          </div>} />
        {!b.available ? <Alert kind="warning">Sicherungsverzeichnis ist im Backend nicht eingebunden (docker-compose: Volume /backups).</Alert> : <>
          {b.service_running === false && <div className="mb-3"><Alert kind="warning">Der Container <code>backup</code> läuft aktuell nicht. Bitte mit <code>docker compose up -d backup</code> starten.</Alert></div>}
          <p className="mb-3 text-sm">Letzte erfolgreiche Sicherung: <strong>{b.last_success ? new Date(b.last_success).toLocaleString("de-DE") : "noch keine"}</strong>{b.last_failure && <span className="text-red-600"> · letzter Fehler {new Date(b.last_failure).toLocaleString("de-DE")}</span>}</p>
          <ul className="max-h-72 divide-y divide-slate-100 overflow-y-auto text-sm dark:divide-white/5">
            {b.files.map((f) => <li key={f.kind + f.name} className="flex items-center gap-3 py-1.5"><span className="min-w-0 flex-1 truncate font-mono text-xs">{f.name}</span><Badge>{f.kind}</Badge><span className="text-xs tabular text-slate-500">{mb(f.size)}</span><a className="text-xs font-medium text-brand-600 hover:underline dark:text-brand-300" href={`/api/admin/system/backups/${encodeURIComponent(f.name)}`}>Download</a></li>)}
          </ul>
          <p className="mt-3 text-xs text-slate-500">Zusätzlich eine Kopie außer Haus ablegen (externer SFTP-/RSync-Speicher oder S3) – siehe docs/betrieb.md.</p>
        </>}
      </Card>
    </div>
  );
}

function Currencies() {
  const [data, setData] = useState<{ currencies: string[]; rates: { currency: string; rate_date: string; rate: string; source: string }[] } | null>(null);
  const [form, setForm] = useState({ currency: "USD", rate: "" });
  const { toast } = useFeedback();
  const load = useCallback(() => { void api<{ currencies: string[]; rates: { currency: string; rate_date: string; rate: string; source: string }[] }>("GET", "/api/currencies").then(setData); }, []);
  useEffect(load, [load]);
  if (!data) return <PageSkeleton stats={0} />;
  return (
    <Card>
      <CardHeader title="Wechselkurse" description="Rechnungen in Fremdwährung werden zum EZB-Referenzkurs des Rechnungsdatums in Euro gebucht; der Steuerbetrag steht zusätzlich in Euro auf der Rechnung. Kurse werden täglich automatisch geholt, sobald ein Kunde in Fremdwährung angelegt ist."
        actions={<Button onClick={async () => { try { const r = await api<{ rates: number }>("POST", "/api/currencies/fetch"); toast(`${r.rates} EZB-Kurse geladen.`); load(); } catch (e) { toast(e instanceof HttpError ? e.message : "Abruf fehlgeschlagen", "error"); } }}>EZB-Kurse abrufen</Button>} />
      {data.rates.length === 0 ? <Empty>Noch keine Kurse.</Empty> : (
        <Table head={<tr><th>Währung</th><th className="text-right">1 EUR =</th><th>Stand</th><th>Quelle</th></tr>}>
          {data.rates.map((r) => <tr key={r.currency}><td className="font-medium">{r.currency}</td><td className="text-right tabular">{Number(r.rate).toLocaleString("de-DE", { maximumFractionDigits: 6 })}</td><td className="tabular">{formatDate(r.rate_date)}</td><td>{r.source}</td></tr>)}
        </Table>
      )}
      <div className="mt-4 flex flex-wrap items-end gap-2">
        <Field label="Währung" className="w-28"><Select value={form.currency} onChange={(e) => setForm({ ...form, currency: e.target.value })}>{data.currencies.filter((c) => c !== "EUR").map((c) => <option key={c}>{c}</option>)}</Select></Field>
        <Field label="Kurs heute (je 1 EUR)" className="w-44"><Input inputMode="decimal" value={form.rate} onChange={(e) => setForm({ ...form, rate: e.target.value })} /></Field>
        <Button disabled={!form.rate} onClick={async () => { try { await api("PUT", `/api/currencies/${form.currency}`, { rate_date: todayBerlin(), rate: form.rate.replace(",", ".") }); toast("Kurs gespeichert."); setForm({ ...form, rate: "" }); load(); } catch (e) { toast(e instanceof HttpError ? e.message : "Fehlgeschlagen", "error"); } }}>Manuell eintragen</Button>
      </div>
    </Card>
  );
}
