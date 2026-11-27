import type { ScanRun } from "../types";
import { Badge, Empty, Pill, SectionHeader, Stat } from "../ui";
import { ago } from "../format";
import type { ViewProps } from "./common";

const STATUS: Record<string, { tone: "ok" | "warn" | "bad" | "muted"; icon: string; text: string }> = {
  ok: { tone: "ok", icon: "✓", text: "Complete" },
  partial: { tone: "warn", icon: "◑", text: "Partial result" },
  failed: { tone: "bad", icon: "✕", text: "Failed" },
  skipped: { tone: "muted", icon: "–", text: "Skipped" },
};

function ScanPanel({ title, plain, run, hits, now, button }: { title: string; plain: string; run: ScanRun | null; hits: Record<string, unknown>[]; now: string; button: React.ReactNode }) {
  const st = run ? STATUS[run.status] ?? STATUS["skipped"] : null;
  return (
    <div className="panel">
      <div className="panel-head">
        <div>
          <h3>{title} {run && <Badge status={run.data_status} />}</h3>
          <p className="muted-text">{plain}</p>
        </div>
        {button}
      </div>
      {!run ? <Empty title="No run recorded yet">Press the button, or wait for the scheduler.</Empty> : (
        <>
          <p>{st && <Pill tone={st.tone} icon={st.icon}>{st.text}</Pill>} <span className="muted-text"> data: {run.data_as_of ?? "n/a"} · started {ago(run.started_at, now)}</span></p>
          <div className="stat-grid small">
            <Stat label="Scanned" value={run.total} />
            <Stat label="Worked" value={run.succeeded} tone="ok" />
            <Stat label="Failed" value={run.failed} tone={run.failed ? "bad" : "muted"} />
            <Stat label="Skipped" value={run.skipped} tone="muted" hint="under the price or volume floor" />
          </div>
          {run.warnings.map((w, i) => <p key={i} className="callout tone-warn">⚠ {w}</p>)}
          <h4>{hits.length} {hits.length === 1 ? "match" : "matches"}</h4>
          {hits.length === 0 ? <p className="muted-text">No stock matched a setup in this run.</p> : (
            <div className="table-wrap">
              <table className="data">
                <thead><tr><th>Stock</th><th>Setup</th><th className="num">Price</th><th>When</th></tr></thead>
                <tbody>
                  {hits.slice(0, 15).map((h, i) => (
                    <tr key={i}>
                      <th scope="row">{String(h.symbol)}</th>
                      <td>{Array.isArray(h.setups) ? (h.setups as string[]).map((s) => s.replace(/_/g, " ")).join(", ") : ""}</td>
                      <td className="num">{String(h.price ?? "")}</td>
                      <td>{String(h.at ?? h.close_date ?? "")}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {hits.length > 15 && <p className="fine">Showing 15 of {hits.length}.</p>}
            </div>
          )}
        </>
      )}
    </div>
  );
}

export default function Scans({ d, lang, run, busy }: ViewProps) {
  const btn = (job: string, label: string) => <button className="btn" disabled={busy !== null} onClick={() => run(job, label)}>{busy === job ? "Running..." : "Run " + label}</button>;
  return (
    <section aria-labelledby="h-scans">
      <SectionHeader id="scans" title="Scans" subtitle="Automatic searches for chart setups across the watched stocks." lang={lang} />
      <p className="callout tone-muted"><b>Timing:</b> the daily scan starts at 09:15 IST on yesterday's closing prices. The opening-range (ORB) scan only works after the first {d.settings.or_minutes} minutes are complete, so its first useful result is about 09:35 IST.</p>
      <p className="muted-text">Watching {d.watchlist.length} stocks: {d.watchlist.join(", ") || "none"}.</p>
      <ScanPanel title="Pre-market daily scan" plain="Looks at yesterday's closing prices: 20-day breakouts, flags, oversold bounces." run={d.scans.daily} hits={d.scan_hits.daily} now={d.now_ist} button={btn("daily_scan", "daily scan")} />
      <ScanPanel title="Opening-range breakout scan" plain="Did a stock close above its first-15-minutes high? Repeats through the day until the entry cut-off." run={d.scans.orb} hits={d.scan_hits.orb} now={d.now_ist} button={btn("orb_scan", "ORB scan")} />
    </section>
  );
}
