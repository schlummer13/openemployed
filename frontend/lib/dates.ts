/** Relative Datumsangaben („heute“, „in 3 Tagen“, „vor 2 Wochen“) – Kalendertage in Europe/Berlin. */

function dayNumber(iso: string): number {
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  return Math.round(Date.UTC(y ?? 1970, (m ?? 1) - 1, d ?? 1) / 86_400_000);
}

export function todayBerlin(): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Europe/Berlin" }).format(new Date());
}

/** Aktueller Monat ("JJJJ-MM") in Europe/Berlin – ohne UTC-Versatz um Mitternacht. */
export function currentMonthBerlin(): string {
  return todayBerlin().slice(0, 7);
}

/** Liste der letzten ``count`` Monate ("JJJJ-MM") ab dem aktuellen Monat in Europe/Berlin (optional inkl. Folgemonat). */
export function recentMonthsBerlin(count = 18, opts?: { offset?: number }): string[] {
  const [y0, m0] = todayBerlin().slice(0, 7).split("-").map(Number);
  const startOffset = opts?.offset ?? 0;
  const out: string[] = [];
  for (let i = 0; i < count; i++) {
    const total = (y0 ?? 2026) * 12 + ((m0 ?? 1) - 1) + startOffset - i;
    const y = Math.floor(total / 12);
    const m = ((total % 12) + 12) % 12 + 1;
    out.push(`${y}-${String(m).padStart(2, "0")}`);
  }
  return out;
}

export function daysFromToday(iso: string, today: string = todayBerlin()): number {
  return dayNumber(iso) - dayNumber(today);
}

export function formatRelative(iso: string, today: string = todayBerlin()): string {
  const diff = daysFromToday(iso, today);
  const abs = Math.abs(diff);
  if (diff === 0) return "heute";
  if (diff === 1) return "morgen";
  if (diff === -1) return "gestern";
  const unit = abs < 14 ? [abs, abs === 1 ? "Tag" : "Tagen"] : abs < 60 ? [Math.round(abs / 7), "Wochen"] : abs < 730 ? [Math.round(abs / 30), "Monaten"] : [Math.round(abs / 365), "Jahren"];
  return diff > 0 ? `in ${unit[0]} ${unit[1]}` : `vor ${unit[0]} ${unit[1]}`;
}

/** Fälligkeit: „fällig in 3 Tagen“, „heute fällig“, „seit 5 Tagen überfällig“ samt Ton für die Darstellung */
export function dueLabel(iso: string, today: string = todayBerlin()): { text: string; tone: "red" | "amber" | "slate" } {
  const diff = daysFromToday(iso, today);
  if (diff < 0) return { text: diff === -1 ? "seit gestern überfällig" : `seit ${formatRelative(iso, today).replace("vor ", "")} überfällig`, tone: "red" };
  if (diff === 0) return { text: "heute fällig", tone: "amber" };
  if (diff <= 3) return { text: `fällig ${formatRelative(iso, today)}`, tone: "amber" };
  return { text: `fällig ${formatRelative(iso, today)}`, tone: "slate" };
}
