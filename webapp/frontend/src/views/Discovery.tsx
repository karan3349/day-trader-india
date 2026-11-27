import type { Pick, RegimeDim } from "../types";
import { Badge, Empty, Meter, SectionHeader } from "../ui";
import { ago, rs } from "../format";
import type { ViewProps } from "./common";

const REGIME_TONE = (label: string): "ok" | "bad" | "warn" | "info" | "muted" =>
  label.includes("BULL") ? "ok" : label.includes("BEAR") ? "bad" : label === "HIGH" ? "warn" : label === "NOT ASSESSED" || label === "UNKNOWN" ? "muted" : "info";

const PLAIN: Record<string, string> = {
  trend: "Is the Nifty rising, falling or going sideways?",
  volatility: "How big are the daily swings compared with the last year?",
  structure: "Is price moving in one direction (TREND) or choppy (RANGE)?",
  breakout: "Did the Nifty close beyond its 20-day high or low today?",
  reversal: "Did the short average cross the long one recently? (a lagging hint)",
  events: "Economic or company events.",
};

function PickTable({ rows, title }: { rows: Pick[]; title: string }) {
  if (rows.length === 0) return null;
  return (
    <div className="table-wrap">
      <table className="data">
        <caption>{title}</caption>
        <thead><tr><th>Stock</th><th>Idea</th><th>Score</th><th>Sector</th><th className="num">Close</th><th>Why it scored</th></tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.symbol}>
              <th scope="row">{r.symbol}</th>
              <td>{r.idea} {r.direction === "bull" ? "(bullish)" : "(bearish)"}</td>
              <td><Meter value={r.score} max={8} label={r.symbol + " score"} /></td>
              <td>{r.sector}</td>
              <td className="num">{rs(r.close)}</td>
              <td>{Object.entries(r.parts).filter(([, v]) => v > 0).map(([k, v]) => k + " +" + v).join(", ")}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function Discovery({ d, lang, run, busy }: ViewProps) {
  const x = d.discovery;
  const refresh = <button className="btn" disabled={busy !== null} onClick={() => run("discovery", "Discovery")}>{busy === "discovery" ? "Running..." : "Refresh discovery"}</button>;
  if (!x) {
    return (
      <section aria-labelledby="h-discovery">
        <SectionHeader id="discovery" title="Stock discovery" subtitle="A morning reading list built from the Nifty trend and a score." lang={lang} actions={refresh} />
        <Empty title="No discovery run yet">It runs at 09:15 IST, or press Refresh discovery. It needs about 5 minutes the first time, and it is off in demo mode.</Empty>
      </section>
    );
  }
  const gateText = x.gate === "bull" ? "BULLISH: only call (CE) ideas" : x.gate === "bear" ? "BEARISH: only put (PE) ideas" : x.gate === "sideways" ? "SIDEWAYS: wait, no ideas" : x.gate;
  const gateTone = x.gate === "bull" ? "ok" : x.gate === "bear" ? "bad" : "muted";
  const dims: [string, string, RegimeDim | undefined][] = x.regime
    ? [["trend", "Trend", x.regime.trend], ["volatility", "Volatility", x.regime.volatility], ["structure", "Structure", x.regime.structure],
       ["breakout", "Breakout", x.regime.breakout], ["reversal", "Reversal watch", x.regime.reversal], ["events", "Events", x.regime.events]]
    : [];
  const maxAbs = Math.max(1, ...x.sectors.map((s) => Math.abs(s.rel_pct)));
  const top = x.sectors.slice(0, 6);
  const bottom = x.sectors.slice(-5).reverse();

  const Bar = ({ s }: { s: { sector: string; rel_pct: number; stocks: number } }) => (
    <li className="bar-row">
      <span className="bar-name">{s.sector}</span>
      <span className="bar-track" role="img" aria-label={s.sector + " is " + s.rel_pct + " points " + (s.rel_pct >= 0 ? "above" : "below") + " the Nifty"}>
        <span className={"bar-fill " + (s.rel_pct >= 0 ? "pos" : "neg")} style={{ width: (Math.abs(s.rel_pct) / maxAbs) * 50 + "%", [s.rel_pct >= 0 ? "left" : "right"]: "50%" }} />
      </span>
      <span className="bar-val">{s.rel_pct > 0 ? "+" : ""}{s.rel_pct}</span>
    </li>
  );

  return (
    <section aria-labelledby="h-discovery">
      <SectionHeader id="discovery" title="Stock discovery" subtitle="A morning reading list built from the Nifty trend and a score. Not a buy signal." lang={lang} actions={refresh} />
      <div className={"hero small tone-bar-" + gateTone}>
        <p className="hero-kicker">Nifty gate · daily bars through {x.day} · calculated {ago(x.created_at, d.now_ist)}</p>
        <h3 className="hero-title">{gateText}</h3>
        <p className="hero-sub">Scored {x.scored ?? "?"} of {x.universe ?? "?"} stocks{x.failed ? " (" + x.failed + " failed)" : ""} · <Badge status="DELAYED" /> {x.source ?? "Yahoo daily bars"}</p>
        {x.note && <p className="hero-sub">{x.note}</p>}
      </div>

      {x.regime && (
        <div className="panel">
          <h3>Nifty market regime</h3>
          <p className="muted-text">Trend and volatility are separate on purpose: a market can be rising and wild at the same time. Calculated from daily bars through {x.regime.date}. It does not change any signal.</p>
          <div className="regime-grid">
            {dims.map(([key, name, dim]) => dim && (
              <div key={key} className={"regime-tile tone-bar-" + REGIME_TONE(dim.label)}>
                <span className="stat-label">{name}</span>
                <span className="stat-value">{dim.label.replace("_", " ")}</span>
                <span className="stat-hint">{PLAIN[key]}</span>
                <details><summary>Why</summary><ul>{dim.reasons.map((r, i) => <li key={i}>{r}</li>)}</ul></details>
              </div>
            ))}
          </div>
        </div>
      )}

      <div className="panel">
        <h3>Reading list: strongest scores</h3>
        <details className="how"><summary>How the score out of 8 works</summary>
          <ul>
            <li><b>Sector +2</b>: the stock's sector beat the Nifty over 20 days.</li>
            <li><b>Trend +2</b>: price above its averages, with higher highs and higher lows.</li>
            <li><b>Breakout +2</b>: today's close beat the 20-day high.</li>
            <li><b>Volume +1</b>: more shares traded than usual.</li>
            <li><b>Liquidity +1</b>: easy to trade (a stock turnover proxy, not the option's liquidity).</li>
          </ul>
          <p>6 to 8 is "GO" for the reading list, 4 to 5 is "WAIT". Our backtests found <b>no proven edge</b> in this score, so treat it as a place to start reading.</p>
        </details>
        {x.picks.length === 0 ? <p className="muted-text">No stock scored 6 or more.</p> : <PickTable rows={x.picks} title="GO: 6 to 8 points" />}
        {x.wait.length > 0 && <details className="more"><summary>WAIT list ({x.wait.length})</summary><PickTable rows={x.wait} title="WAIT: 4 to 5 points" /></details>}
        <p className="callout tone-muted">The option contract (expiry, strike, delta) is not chosen here: it needs live Angel One option data, which is not connected.</p>
      </div>

      {x.sectors.length > 0 && (
        <div className="panel">
          <h3>Sector strength against the Nifty (20 days, percentage points)</h3>
          <p className="muted-text">A "+" means the sector beat the Nifty; a "-" means it lagged. "Strongest" is only the best of the list, so it can still be negative.</p>
          <div className="two-col">
            <div><h4>Strongest</h4><ul className="bars">{top.map((s) => <Bar key={s.sector} s={s} />)}</ul></div>
            <div><h4>Weakest</h4><ul className="bars">{bottom.map((s) => <Bar key={s.sector} s={s} />)}</ul></div>
          </div>
        </div>
      )}

      <div className="panel">
        <h3>Option picks: forward paper test</h3>
        <p>{d.option_forward.picks_logged} picks logged, {d.option_forward.picks_marked} re-priced.</p>
        <p className="fine">{d.option_forward.note} It stays empty until Angel One option data is connected.</p>
      </div>
    </section>
  );
}
