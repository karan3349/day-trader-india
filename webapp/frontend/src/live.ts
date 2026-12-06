import { useEffect, useRef, useState } from "react";

export type Breakout = "closed_above" | "above_wait_close" | "inside" | "below" | null;

export interface LiveTrade { id: number; entry: number; qty: number; stop: number | null; target: number | null; pnl: number | null; pnl_pct: number | null }
export interface LiveRow {
  symbol: string; role: "trade" | "candidate" | "orb" | "pick" | "watch" | "liquid"; ltp: number | null; prev_close: number | null; change_pct: number | null;
  source: string | null; price_time: string | null; age_s: number | null; status: string; bid: number | null; ask: number | null;
  volume: number | null; open: number | null; high: number | null; low: number | null;
  or_high: number | null; or_low: number | null; or_mid: number | null; vwap: number | null;
  last_close: number | null; last_bar_end: string | null; breakout: Breakout; spark: number[]; trades: LiveTrade[];
}
export interface LiveSnap {
  now_ist: string; phase: string; mode: "demo" | "real"; source: string; kind: string; interval_s: number; has_quotes: boolean;
  feed: { status: string; detail: string } | null; rows: LiveRow[]; errors: Record<string, string>; note: string;
}
export interface ChartBar { t: number; o: number; h: number; l: number; c: number; v: number }
export interface ChartView {
  symbol: string; status: string | null; source: string | null; error: string | null; as_of: string | null;
  bars: ChartBar[]; vwap: { t: number; v: number }[];
  levels: { or_high: number | null; or_low: number | null; or_mid: number | null; vwap: number | null; prev_close: number | null } | null;
  trades: { id: number; entry_price: number; qty: number; stop: number | null; target: number | null }[];
}
export interface LiveEvent { id: number; at: string; kind: "breakout" | "status" | "feed" | "info"; tone: "ok" | "bad" | "warn" | "info"; symbol?: string; text: string }

/** One Server-Sent Events connection to /api/stream. The browser reconnects by itself after a drop. */
export function useLive() {
  const [snap, setSnap] = useState<LiveSnap | null>(null);
  const [connected, setConnected] = useState(false);
  const [receivedAt, setReceivedAt] = useState(0);
  const [events, setEvents] = useState<LiveEvent[]>([]);
  const prev = useRef<Record<string, LiveRow>>({});
  const seq = useRef(0);

  useEffect(() => {
    const es = new EventSource("/api/stream");
    es.onopen = () => setConnected(true);
    es.onerror = () => setConnected(false);
    es.addEventListener("live", (ev) => {
      let s: LiveSnap;
      try { s = JSON.parse((ev as MessageEvent).data); } catch { return; }
      setConnected(true);
      setReceivedAt(Date.now());
      const fresh: LiveEvent[] = [];
      const add = (e: Omit<LiveEvent, "id" | "at">) => fresh.push({ ...e, id: ++seq.current, at: s.now_ist });
      const first = Object.keys(prev.current).length === 0;
      for (const r of s.rows) {
        const p = prev.current[r.symbol];
        if (first || !p) {
          if (r.breakout === "closed_above") add({ kind: "breakout", tone: "ok", symbol: r.symbol, text: "5-min close above range high " + fx(r.or_high) });
          continue;
        }
        if (p.breakout !== r.breakout) {
          if (r.breakout === "closed_above") add({ kind: "breakout", tone: "ok", symbol: r.symbol, text: "5-min bar CLOSED above range high " + fx(r.or_high) });
          else if (r.breakout === "above_wait_close") add({ kind: "breakout", tone: "warn", symbol: r.symbol, text: "price above range high " + fx(r.or_high) + ": wait for the 5-min close" });
          else if (r.breakout === "below") add({ kind: "breakout", tone: "bad", symbol: r.symbol, text: "price below range low " + fx(r.or_low) });
          else if (r.breakout === "inside" && p.breakout) add({ kind: "breakout", tone: "info", symbol: r.symbol, text: "back inside the opening range" });
        }
        if (p.status !== r.status) add({ kind: "status", tone: r.status === "LIVE" ? "ok" : r.status === "STALE" || r.status === "UNAVAILABLE" ? "bad" : "info", symbol: r.symbol, text: "price " + p.status + " → " + r.status });
        for (const t of r.trades) {
          const pt = p.trades.find((x) => x.id === t.id);
          if (r.ltp != null && pt && p.ltp != null) {
            if (t.stop != null && p.ltp > t.stop && r.ltp <= t.stop) add({ kind: "info", tone: "bad", symbol: r.symbol, text: "price at or under your stop " + fx(t.stop) });
            if (t.target != null && p.ltp < t.target && r.ltp >= t.target) add({ kind: "info", tone: "ok", symbol: r.symbol, text: "price reached your target " + fx(t.target) });
          }
        }
      }
      prev.current = Object.fromEntries(s.rows.map((r) => [r.symbol, r]));
      if (fresh.length) setEvents((x) => [...fresh.reverse(), ...x].slice(0, 80));
      setSnap(s);
    });
    return () => es.close();
  }, []);

  return { snap, connected, receivedAt, events };
}

/** A 1-second heartbeat so ages ("4s") and the clock move between server events. */
export function useTick(ms = 1000) {
  const [, set] = useState(0);
  useEffect(() => { const h = setInterval(() => set((x) => x + 1), ms); return () => clearInterval(h); }, [ms]);
  return Date.now();
}

export async function loadChart(sym: string): Promise<ChartView> {
  const r = await fetch("/api/chart/" + encodeURIComponent(sym));
  if (!r.ok) throw new Error("chart: HTTP " + r.status);
  return r.json();
}

export const fx = (n: number | null | undefined, d = 2) => (n == null ? "n/a" : n.toLocaleString("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d }));

export function ageText(s: number | null): string {
  if (s == null) return "n/a";
  if (s < 60) return Math.round(s) + "s";
  if (s < 3600) return Math.round(s / 60) + "m";
  if (s < 86400 * 2) return Math.round(s / 3600) + "h";
  return Math.round(s / 86400) + "d";
}
