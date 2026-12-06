export type Status = "LIVE" | "DELAYED" | "STALE" | "DEMO" | "UNAVAILABLE" | "OK" | "PARTIAL" | "OFF";
export interface Source { source_name: string; url: string }
export interface Analysis {
  status: "ok" | "unavailable" | "pending";
  message?: string;
  model?: string;
  data?: {
    facts: string[]; inference: string[]; event_category: string;
    affected: { symbols: string[]; sector: string | null; mapping_confidence: string };
    impact: string; time_horizon: { value: string; why: string }; evidence: string[]; counterpoints: string[];
    uncertainty: string[]; invalidation: string[]; confirmation: string; sources: { url: string; published_at: string | null }[];
    market_reaction?: { reacted: string; basis: string; data_status: string; as_of: string | null; source: string };
  };
}
export interface NewsItem {
  id: number; headline: string; summary: string; source_name: string; kind: string; url: string;
  published_at: string | null; fetched_at: string; symbols: string[]; mapping_confidence: string;
  priority: number; data_status: string; sources: Source[]; analysis: Analysis;
}
export interface Card {
  key: string; symbol: string; market: string; state: string; why: string; setup: string | null;
  entry: number | null; stop: number | null; target: number | null; reward_risk: number | null; qty: number | null;
  condition: string | null; invalidation: string[] | null; uncertainties: string[]; disclaimer: string;
  risk: { verdict: string; reasons: string[]; warnings?: string[] } | null;
  news: { headline: string; source_name: string; kind: string; published_at: string | null; sources: Source[]; analysis_status: string; impact: string | null; summary: string[] };
  market_response: { reacted: string; basis: string; data_status: string; as_of: string | null; source: string } | null;
  data: { status: Status; source: string; as_of: string | null; error: string | null } | null;
}
export interface Provider { name: string; kind: string; status: Status; detail: string; as_of: string | null; updated_at: string }
export interface ScanRun {
  id: number; kind: string; started_at: string; data_as_of: string | null; status: string; total: number; succeeded: number;
  failed: number; skipped: number; partial: number; warnings: string[]; data_status: string; source?: string;
}
export interface Trade {
  id: number; symbol: string; entry_price: number; qty: number; stop: number | null; target: number | null; price: number | null;
  pnl: number | null; pnl_pct: number | null; to_stop_pct: number | null; to_target_pct: number | null;
  data_status: Status; source: string; as_of: string | null; warnings: string[]; news: NewsItem[]; error: string | null;
}
export interface Pick {
  symbol: string; sector: string | null; direction: string; idea: string; score: number; decision: string;
  parts: Record<string, number>; close: number; turnover_cr: number; atr: number; option?: OptionPick;
}
export interface OptionMetrics {
  symbol: string; strike: number; cp: string; expiry: string; lot: number; dte: number | null; bid: number | null; ask: number | null;
  spread_pct?: number; delta: number | null; iv: number | null; oi: number | null; volume: number | null; cost?: number; data_status: Status;
  quote_time?: string;
}
export interface OptionPick { status: string; message?: string; chosen?: OptionMetrics | null; expiry?: string }
export interface OptionForward {
  picks_logged: number; picks_marked: number; avg_return_pct: number | null; win_rate_pct: number | null; note: string;
  rows: { contract: string; day: string; score: number; last_mark: string; return_pct: number | null; best_pct: number; marks: number }[];
}
export interface RegimeDim { label: string; reasons: string[]; values: Record<string, number | string | null> }
export interface Regime {
  date: string; bars_used: number; note: string; definitions: Record<string, string>;
  trend: RegimeDim; volatility: RegimeDim; structure: RegimeDim; breakout: RegimeDim; reversal: RegimeDim; events: RegimeDim;
}
export interface Discovery {
  regime?: Regime;
  day: string; gate: string; index_close?: number; note?: string; created_at: string; universe?: number; scored?: number;
  failed?: number; source?: string; sectors: { sector: string; rel_pct: number; stocks: number }[]; picks: Pick[]; wait: Pick[];
}
export interface Dashboard {
  discovery: Discovery | null;
  option_forward: OptionForward;
  mode: "demo" | "real"; now_ist: string; banners: string[]; disclaimer: string; watchlist: string[];
  market: { phase: string; now_ist: string; day: { status: string; reason: string } };
  settings: { or_minutes: number; max_data_age_min: number; market_provider: string; ai_configured: boolean; ai_provider: string };
  providers: Provider[];
  scans: { daily: ScanRun | null; orb: ScanRun | null };
  scan_hits: { daily: Record<string, unknown>[]; orb: Record<string, unknown>[] };
  news: NewsItem[]; candidates: Card[]; trades: Trade[];
  alerts: { id: number; severity: string; symbol: string; kind: string; message: string; created_at: string }[];
  history: { scans: ScanRun[]; news: { id: number; started_at: string; status: string; new_items: number; errors: string[]; sources: Record<string, { status: string; detail: string }>; analysed: number; ai_failed: number }[]; jobs: { job_key: string; name: string; scheduled_for: string; status: string; summary: string }[] };
}
