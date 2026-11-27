const clockFmt = new Intl.DateTimeFormat("en-GB", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", hour12: false });
const dayFmt = new Intl.DateTimeFormat("en-GB", { timeZone: "Asia/Kolkata", day: "2-digit", month: "short" });

/** "15:07" in IST, or "n/a". */
export function clock(iso: string | null | undefined): string {
  if (!iso) return "n/a";
  const d = new Date(iso);
  return isNaN(d.getTime()) ? "n/a" : clockFmt.format(d);
}

/** "27 Nov, 15:07 IST". */
export function when(iso: string | null | undefined): string {
  if (!iso) return "n/a";
  const d = new Date(iso);
  return isNaN(d.getTime()) ? "n/a" : dayFmt.format(d) + ", " + clockFmt.format(d) + " IST";
}

/** "5 min ago" / "3 h ago" / "2 days ago" against `now` (the server's clock, so the demo clock works too). */
export function ago(iso: string | null | undefined, now: string): string {
  if (!iso) return "n/a";
  const a = new Date(iso).getTime();
  const b = new Date(now).getTime();
  if (isNaN(a) || isNaN(b)) return "n/a";
  const m = Math.round((b - a) / 60000);
  if (m < 1) return "just now";
  if (m < 60) return m + " min ago";
  if (m < 60 * 36) return Math.round(m / 60) + " h ago";
  return Math.round(m / 1440) + " days ago";
}

export const rs = (n: number | null | undefined): string => (n == null ? "n/a" : "Rs " + n.toLocaleString("en-IN", { maximumFractionDigits: 2, minimumFractionDigits: 2 }));
export const num = (n: number | null | undefined, d = 2): string => (n == null ? "n/a" : n.toFixed(d));
export const plural = (n: number, one: string, many?: string): string => n + " " + (n === 1 ? one : many ?? one + "s");
