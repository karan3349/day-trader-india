import { Badge, Pill, SectionHeader } from "../ui";
import { ago, when } from "../format";
import type { ViewProps } from "./common";

const MEANING: [string, string][] = [
  ["LIVE", "A real-time feed. Yahoo is never LIVE. Angel One shows LIVE only if you declared it real-time and its exchange timestamps are fresh right now."],
  ["DELAYED", "Fresh enough for the strategy but late. Yahoo is always at best DELAYED, never real-time."],
  ["STALE", "Too old to use. The desk will not build an idea from it."],
  ["DEMO", "Sample data for practice. Not the real market."],
  ["UNAVAILABLE", "The source failed. You see 'feed unavailable', never a quiet empty list."],
  ["PARTIAL", "Some of it worked and some failed."],
  ["UNVERIFIED", "The feed's exchange time disagrees with this PC's clock (time zone or clock problem), so freshness cannot be trusted."],
  ["CLOSED", "The market is not open, so the feed is not being judged."],
];

export default function System({ d, lang }: ViewProps) {
  const ai = d.settings.ai_provider;
  return (
    <section aria-labelledby="h-system">
      <SectionHeader id="system" title="System health" subtitle="Are the data sources working, and how fresh are they?" lang={lang} />

      <div className="panel">
        <h3>Data sources</h3>
        <div className="provider-grid">
          {d.providers.length === 0 && <p className="muted-text">No source has been called yet. Run a refresh.</p>}
          {d.providers.map((p) => (
            <div key={p.name} className="provider">
              <div className="provider-head"><b>{p.name}</b> <Badge status={p.status} /></div>
              <p>{String(p.status).toUpperCase() === "UNAVAILABLE" ? "Feed unavailable: " : ""}{p.detail || "no detail"}</p>
              <p className="fine">data as of {p.as_of ? when(p.as_of) : "n/a"} · checked {ago(p.updated_at, d.now_ist)}</p>
            </div>
          ))}
        </div>
      </div>

      <div className="two-col">
        <div className="panel">
          <h3>What the badges mean</h3>
          <dl className="meaning">{MEANING.map(([k, v]) => <div key={k}><dt><Badge status={k} /></dt><dd>{v}</dd></div>)}</dl>
        </div>
        <div className="panel">
          <h3>How this desk is set up</h3>
          <ul className="plain-list">
            <li>Mode: <b>{d.mode === "demo" ? "DEMO (sample data)" : "real data"}</b></li>
            <li>Prices: {d.settings.market_provider === "angel" ? "Angel One candles (see the feed card above for freshness)" : "Yahoo Finance (unofficial, delayed)"}. Data older than {d.settings.max_data_age_min} minutes counts as STALE.</li>
            <li>News analysis: <b>{ai === "claude_session" ? "Claude in your VS Code session (nothing sent to any AI service)" : d.settings.ai_configured ? ai + " (API)" : "not configured"}</b></li>
            <li>Opening range: {d.settings.or_minutes} minutes</li>
            <li>Orders: <Pill tone="ok" icon="🛡">this app never places, changes or cancels an order</Pill></li>
          </ul>
        </div>
      </div>

      <div className="panel">
        <h3>Run history</h3>
        <p className="muted-text">Every run is recorded, including failures and partial results.</p>
        <div className="table-wrap">
          <table className="data">
            <thead><tr><th>When</th><th>Kind</th><th>Status</th><th>Details</th></tr></thead>
            <tbody>
              {d.history.scans.map((r) => (
                <tr key={"s" + r.id}><td>{when(r.started_at)}</td><td>{r.kind} scan</td><td>{r.status}</td><td>{r.total} scanned, {r.succeeded} worked, {r.failed} failed, {r.skipped} skipped</td></tr>
              ))}
              {d.history.news.map((r) => (
                <tr key={"n" + r.id}><td>{when(r.started_at)}</td><td>news</td><td>{r.status}</td><td>{r.new_items} new, {r.analysed} analysed{r.errors.length ? "; " + r.errors.slice(0, 2).join(" | ") : ""}</td></tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  );
}
