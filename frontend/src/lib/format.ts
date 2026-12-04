/**
 * Deterministic formatting shared by server and client renders.
 * Timestamps are stored in UTC and displayed in Asia/Dhaka (UTC+6, no DST).
 * We offset manually instead of relying on ICU data so SSR and hydration match.
 */

const DHAKA_OFFSET_MS = 6 * 60 * 60 * 1000;
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const pad = (n: number) => String(n).padStart(2, "0");

function shifted(iso: string): Date | null {
  const ms = Date.parse(iso);
  if (Number.isNaN(ms)) return null;
  return new Date(ms + DHAKA_OFFSET_MS);
}

/** "14:02:05" in Dhaka time. */
export function timeDhaka(iso: string | null | undefined, seconds = true): string {
  if (!iso) return "unknown";
  const d = shifted(iso);
  if (!d) return "invalid time";
  const hm = `${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`;
  return seconds ? `${hm}:${pad(d.getUTCSeconds())}` : hm;
}

/** "04 Dec 2026, 14:02:05" in Dhaka time. */
export function dateTimeDhaka(iso: string | null | undefined, seconds = true): string {
  if (!iso) return "unknown";
  const d = shifted(iso);
  if (!d) return "invalid time";
  return `${pad(d.getUTCDate())} ${MONTHS[d.getUTCMonth()]} ${d.getUTCFullYear()}, ${timeDhaka(iso, seconds)}`;
}

export const TZ_LABEL = "UTC+6";

export function windowDhaka(w: { start: string; end: string }): string {
  return `${timeDhaka(w.start, false)}–${timeDhaka(w.end, false)} ${TZ_LABEL}`;
}

export function minutesBetween(a: string, b: string): number {
  return Math.round((Date.parse(b) - Date.parse(a)) / 60000);
}

const intFmt = new Intl.NumberFormat("en-US");
export function int(n: number | null | undefined): string {
  if (n === null || n === undefined) return "unknown";
  return intFmt.format(n);
}

/** Percentage with adaptive precision: 14.2%, 0.0699%, 100%. */
export function pct(numerator: number | null | undefined, denominator: number | null | undefined): string {
  if (numerator === null || numerator === undefined || !denominator) return "unknown";
  return pctOf(numerator / denominator);
}

export function pctOf(fraction: number | null | undefined): string {
  if (fraction === null || fraction === undefined || Number.isNaN(fraction)) return "unknown";
  const p = fraction * 100;
  if (p === 0) return "0%";
  if (p === 100) return "100%";
  if (Math.abs(p) >= 1) return `${trim(p.toFixed(2))}%`;
  if (Math.abs(p) >= 0.01) return `${trim(p.toFixed(4))}%`;
  return `${p.toPrecision(2)}%`;
}

function trim(s: string): string {
  return s.includes(".") ? s.replace(/0+$/, "").replace(/\.$/, "") : s;
}

export function burn(x: number | null | undefined): string {
  if (x === null || x === undefined) return "unknown";
  if (x >= 100) return `${trim(x.toFixed(0))}×`;
  if (x >= 10) return `${trim(x.toFixed(2))}×`;
  return `${trim(x.toFixed(3))}×`;
}

export function ratio(n: number | null | undefined, d: number | null | undefined, unit = ""): string {
  if (n === null || n === undefined || d === null || d === undefined) return "unknown";
  return `${int(n)} of ${int(d)}${unit ? ` ${unit}` : ""}`;
}

export function shortSha(sha: string | null | undefined): string {
  return sha ? sha.slice(0, 7) : "unknown";
}

export function shortDigest(d: string | null | undefined): string {
  if (!d) return "unknown";
  return d.replace(/^sha256:/, "").slice(0, 12);
}

export function duration(ms: number): string {
  if (ms < 1000) return `${ms} ms`;
  return `${(ms / 1000).toFixed(1)} s`;
}
