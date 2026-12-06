import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import LiveChart from "../LiveChart";
import { ageText, fx, type LiveEvent, type LiveRow, type LiveSnap } from "../live";
import { clock } from "../format";
import { Badge } from "../ui";
import { countStates, STATE_META, type ViewProps } from "./common";

export interface LiveProps extends ViewProps {
  live: { snap: LiveSnap | null; connected: boolean; receivedAt: number; events: LiveEvent[] };
  theme: string;
}

type Tone = "ok" | "bad" | "warn" | "info" | "muted" | "purple";

const ROLE: Record<string, { text: string; tone: Tone; title: string }> = {
  trade: { text: "POS", tone: "info", title: "one of your open trades" },
  candidate: { text: "IDEA", tone: "ok", title: "a news-based idea" },
  orb: { text: "ORB", tone: "warn", title: "a hit in the latest opening-range scan" },
  pick: { text: "PICK", tone: "purple", title: "on the morning discovery list" },
  watch: { text: "WATCH", tone: "muted", title: "on your watchlist" },
  liquid: { text: "LIQ", tone: "muted", title: "a very liquid F&O stock shown to fill the panel; it is NOT an idea" },
};
const BREAK: Record<string, { text: string; tone: Tone; title: string }> = {
  closed_above: { text: "▲ CLOSED > OR", tone: "ok", title: "the last 5-minute bar CLOSED above the opening-range high: the rule's trigger condition" },
  above_wait_close: { text: "◐ > OR · WAIT", tone: "warn", title: "only the live price is above the range high; it is not a signal until a 5-minute bar closes above it" },
  inside: { text: "IN RANGE", tone: "muted", title: "between the opening-range low and high" },
  below: { text: "▼ < OR LOW", tone: "bad", title: "below the opening-range low" },
  none: { text: "NO RANGE", tone: "muted", title: "the 15-minute opening range is not complete yet" },
};
const DIM = new Set(["STALE", "CLOSED", "UNAVAILABLE"]);

export function Panel({ title, tag, tone = "ok", className = "", right, children }: { title: string; tag?: ReactNode; tone?: Tone; className?: string; right?: ReactNode; children: ReactNode }) {
  return (
    <section className={"tp " + className}>
      <header className="tp-head">
        <span className={"tp-dot t-" + tone} aria-hidden="true" />
        <h3 className="tp-title">{title}</h3>
        <span className="spacer" />
        {right}
        {tag && <span className={"tp-tag t-" + tone}>{tag}</span>}
      </header>
      <div className="tp-body">{children}</div>
    </section>
  );
}

function Chip({ tone, title, children }: { tone: Tone; title?: string; children: ReactNode }) {
  return <span className={"chipx t-" + tone} title={title}>{children}</span>;
}

/** A number that flashes green or red for a moment when it changes. */
function Flash({ v, className = "", children }: { v: number | null; className?: string; children: ReactNode }) {
  const prev = useRef(v);
  const [cls, setCls] = useState("");
  const [n, setN] = useState(0);
  useEffect(() => {
    if (prev.current != null && v != null && v !== prev.current) {
      setCls(v > prev.current ? "flash-up" : "flash-down");
      setN((x) => x + 1);
    }
    prev.current = v;
  }, [v]);
  return <span key={n} className={"num " + cls + " " + className}>{children}</span>;
}

function Spark({ data, ref1 }: { data: number[]; ref1?: number | null }) {
  if (data.length < 2) return <svg className="spark" viewBox="0 0 100 28" aria-hidden="true" />;
  const all = ref1 != null ? [...data, ref1] : data;
  const lo = Math.min(...all), hi = Math.max(...all), span = hi - lo || 1;
  const y = (v: number) => 26 - ((v - lo) / span) * 24;
  const pts = data.map((v, i) => (i * 100) / (data.length - 1) + "," + y(v).toFixed(1)).join(" ");
  const up = data[data.length - 1] >= data[0];
  return (
    <svg className="spark" viewBox="0 0 100 28" preserveAspectRatio="none" aria-hidden="true">
      {ref1 != null && <line x1="0" x2="100" y1={y(ref1)} y2={y(ref1)} className="spark-ref" />}
      <polyline points={pts + " 100,28 0,28"} className={"spark-fill " + (up ? "up" : "down")} />
      <polyline points={pts} className={"spark-line " + (up ? "up" : "down")} />
    </svg>
  );
}

function pct(n: number | null) {
  return n == null ? "n/a" : (n > 0 ? "+" : "") + n.toFixed(2) + "%";
}

function countdown(nowIso: string, phase: string): string {
  const now = new Date(nowIso);
  const ist = new Date(now.getTime() + (330 + now.getTimezoneOffset()) * 60000);
  const mins = ist.getHours() * 60 + ist.getMinutes() + ist.getSeconds() / 60;
  const fmt = (m: number) => (m >= 60 ? Math.floor(m / 60) + "h " : "") + Math.floor(m % 60) + "m";
  if (phase === "open") return "closes in " + fmt(15 * 60 + 30 - mins);
  if (phase === "pre-open") return "opens in " + fmt(9 * 60 + 15 - mins);
  return phase === "closed" ? "market holiday or weekend" : "closed for the day";
}

export default function Live({ d, go, live, theme }: LiveProps) {
  const { snap, connected, receivedAt, events } = live;
  const [sel, setSel] = useState<string | null>(null);
  const [, tick] = useState(0);
  useEffect(() => { const h = setInterval(() => tick((x) => x + 1), 1000); return () => clearInterval(h); }, []);

  const rows = snap?.rows ?? [];
  const symbol = sel && rows.some((r) => r.symbol === sel) ? sel : rows[0]?.symbol ?? null;
  const row = rows.find((r) => r.symbol === symbol);
  const demo = (snap?.mode ?? d.mode) === "demo";
  const elapsed = receivedAt ? (Date.now() - receivedAt) / 1000 : 0;
  const lost = !connected || (snap != null && elapsed > snap.interval_s * 3 + 5);       // no event for 3 ticks: the stream is down
  const nowIso = snap ? (demo ? snap.now_ist : new Date(new Date(snap.now_ist).getTime() + elapsed * 1000).toISOString()) : d.now_ist;
  const ageOf = (r: LiveRow) => (r.age_s == null ? null : r.age_s + (demo ? 0 : elapsed));
  const shownStatus = (r: LiveRow) => (lost ? "STALE" : r.status);

  const counts = countStates(d.candidates);
  const positions = rows.flatMap((r) => r.trades.map((t) => ({ ...t, symbol: r.symbol, ltp: r.ltp, status: shownStatus(r) })));
  const pnl = positions.reduce((a, t) => a + (t.pnl ?? 0), 0);
  const priced = positions.filter((t) => t.pnl != null).length;
  const confirmed = rows.filter((r) => r.breakout === "closed_above").length;
  const next = snap ? Math.max(0, Math.ceil(snap.interval_s - elapsed)) : null;
  const moves = rows.map((r) => r.change_pct ?? 0);
  const maxMove = Math.max(0.5, ...moves.map(Math.abs));

  const trace = useMemo(() => {
    const out: { key: string; at: string; tag: string; tone: Tone; text: string }[] = [];
    for (const e of events) out.push({ key: "e" + e.id, at: e.at, tag: e.kind, tone: e.tone, text: (e.symbol ? e.symbol + " " : "") + e.text });
    for (const a of d.alerts) out.push({ key: "a" + a.id, at: a.created_at, tag: "alert", tone: a.severity === "high" ? "bad" : "warn", text: a.symbol + " " + a.message });
    for (const j of d.history.jobs) out.push({ key: "j" + j.job_key, at: j.scheduled_for, tag: j.name, tone: j.status === "done" ? "info" : j.status === "failed" ? "bad" : "muted", text: j.name.replace("_", " ") + " " + j.status });
    return out.sort((a, b) => (a.at < b.at ? 1 : a.at > b.at ? -1 : 0)).slice(0, 60);
  }, [events, d.alerts, d.history.jobs]);

  const ideas = d.candidates.filter((c) => c.state !== "NO TRADE");
  const feedStatus = lost ? "STALE" : demo ? "DEMO" : snap?.feed?.status ?? (snap?.kind === "realtime" ? "LIVE" : "DELAYED");

  return (
    <section className="desk" aria-label="Live desk">
      {/* ---------------------------------------------------------------- KPI strip */}
      <div className="kpis">
        <div className="kpi kpi-brand">
          <span className="kpi-k">◉ NSE CASH · INTRADAY · LONG ONLY</span>
          <span className="kpi-brandname">DAY-TRADE <b>DESK</b></span>
          <span className="kpi-sub">decision support · never places orders</span>
        </div>
        <div className="kpi kpi-bars" title="Today's change of each tracked stock, as bars (green up, red down)">
          <span className="kpi-k">{rows.length}-STOCK MOVE</span>
          <div className="mini-bars" aria-hidden="true">
            {moves.map((m, i) => <i key={i} className={m >= 0 ? "up" : "down"} style={{ height: Math.max(8, (Math.abs(m) / maxMove) * 100) + "%" }} />)}
          </div>
        </div>
        <div className="kpi">
          <span className="kpi-k">MARKET</span>
          <span className={"kpi-v " + (snap?.phase === "open" ? "t-ok" : "t-muted")}>{(snap?.phase ?? d.market.phase).toUpperCase()}</span>
          <span className="kpi-sub">{countdown(nowIso, snap?.phase ?? d.market.phase)}</span>
        </div>
        <div className="kpi">
          <span className="kpi-k">OPEN P&amp;L</span>
          <span className={"kpi-v " + (pnl > 0 ? "t-ok" : pnl < 0 ? "t-bad" : "")}>{positions.length ? (pnl >= 0 ? "+" : "−") + "₹" + fx(Math.abs(pnl)) : "none"}</span>
          <span className="kpi-sub">{positions.length ? priced + " of " + positions.length + " priced" : "no open trades"}</span>
        </div>
        <div className="kpi">
          <span className="kpi-k">IDEAS</span>
          <span className={"kpi-v " + (counts["CANDIDATE"] ? "t-ok" : "")}>{counts["CANDIDATE"]}<small> ready</small></span>
          <span className="kpi-sub">{counts["CONDITIONAL"]} waiting for a trigger</span>
        </div>
        <div className="kpi">
          <span className="kpi-k">CLOSED &gt; OR HIGH</span>
          <span className={"kpi-v " + (confirmed ? "t-ok" : "")}>{confirmed}<small>/{rows.length}</small></span>
          <span className="kpi-sub">5-min close, not a tick</span>
        </div>
        <div className="kpi kpi-clock">
          <span className="kpi-clock-v">{new Intl.DateTimeFormat("en-GB", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false }).format(new Date(nowIso))} <small>IST</small></span>
          <span className="kpi-sub"><Badge status={feedStatus} /> {lost ? "stream lost, reconnecting" : next != null ? "next update " + next + "s" : "connecting"}</span>
        </div>
      </div>

      {/* ---------------------------------------------------------------- watchlist + chart */}
      <div className="desk-grid">
        <Panel className="g-watch" title={"Live watch · " + rows.length + " stocks"} tone={lost ? "bad" : "ok"}
          tag={lost ? "STREAM LOST" : demo ? "DEMO" : snap?.has_quotes ? "QUOTES " + snap.interval_s + "s" : "5-MIN BARS"}>
          {!snap ? <p className="tp-empty">{connected ? "waiting for the first update..." : "connecting to the live stream..."}</p> : rows.length === 0 ? (
            <p className="tp-empty">No stocks to watch yet. Open trades, ideas, ORB hits and discovery picks appear here.</p>
          ) : (
            <table className="wl">
              <thead><tr><th>SYMBOL</th><th className="r">LTP</th><th className="r">CHG</th><th className="hide-s">TODAY</th><th>OPENING RANGE</th><th className="r">AGE</th></tr></thead>
              <tbody>
                {rows.map((r) => {
                  const st = shownStatus(r), dim = DIM.has(st), b = BREAK[r.breakout ?? "none"];
                  return (
                    <tr key={r.symbol} className={(r.symbol === symbol ? "sel " : "") + (dim ? "dim" : "")} onClick={() => setSel(r.symbol)}
                      tabIndex={0} onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && setSel(r.symbol)} aria-selected={r.symbol === symbol}>
                      <td><b className="sym">{r.symbol}</b> <Chip tone={ROLE[r.role].tone} title={ROLE[r.role].title}>{ROLE[r.role].text}</Chip></td>
                      <td className="r"><Flash v={r.ltp}>{fx(r.ltp)}</Flash></td>
                      <td className={"r num " + ((r.change_pct ?? 0) >= 0 ? "t-ok" : "t-bad")}>{pct(r.change_pct)}</td>
                      <td className="hide-s"><Spark data={r.spark} ref1={r.or_high} /></td>
                      <td><Chip tone={b.tone} title={b.title}>{b.text}</Chip>{r.or_high != null && <span className="or-num"> {fx(r.or_high)}</span>}</td>
                      <td className="r" title={(r.source ?? "") + (r.price_time ? " at " + r.price_time.slice(11, 19) + " IST" : "")}>
                        <span className={"age s-" + st.toLowerCase()}>{ageText(ageOf(r))}</span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
          <p className="tp-note">⚑ {snap?.note ?? "A price above the range high is not a signal: the rule needs a 5-minute bar to CLOSE above it."}
            {snap && !snap.has_quotes && !demo && " Prices here are the last closed 5-minute bar (this provider has no quote call)."}</p>
          {snap && Object.keys(snap.errors).length > 0 && (
            <details className="tp-errs"><summary>{Object.keys(snap.errors).length} price problem(s)</summary>
              <ul>{Object.entries(snap.errors).map(([k, v]) => <li key={k}><b>{k}</b> {v}</li>)}</ul></details>
          )}
        </Panel>

        <Panel className="g-chart" title={symbol ? symbol + " · 5-MIN" : "CHART"} tone={row && DIM.has(shownStatus(row)) ? "muted" : "ok"}
          tag={row ? shownStatus(row) : undefined}
          right={row && (
            <span className="chart-quote">
              <Flash v={row.ltp} className="big">{fx(row.ltp)}</Flash>
              <span className={"num " + ((row.change_pct ?? 0) >= 0 ? "t-ok" : "t-bad")}>{pct(row.change_pct)}</span>
              {row.vwap != null && <span className="muted-mono">VWAP {fx(row.vwap)} · {row.ltp != null && row.ltp >= row.vwap ? "above" : "below"}</span>}
            </span>
          )}>
          {symbol ? <LiveChart symbol={symbol} row={row} theme={theme} /> : <p className="tp-empty">Pick a stock on the left.</p>}
        </Panel>

        {/* ---------------------------------------------------------------- ideas */}
        <Panel className="g-ideas" title="Ideas · news + price + risk" tone="ok" tag={ideas.length + " ACTIVE"}
          right={<button className="tp-link" onClick={() => go("candidates")}>all ideas →</button>}>
          {ideas.length === 0 ? <p className="tp-empty">No idea passes every rule right now. {counts["NO TRADE"]} were checked and turned down; that is normal.</p> : (
            <ul className="ideas">
              {ideas.slice(0, 8).map((c) => {
                const m = STATE_META[c.state] ?? STATE_META["WATCH"];
                const r = rows.find((x) => x.symbol === c.symbol);
                return (
                  <li key={c.key} className={"idea-row t-" + m.tone} onClick={() => setSel(c.symbol)}>
                    <Chip tone={m.tone}>{m.icon} {c.state}</Chip>
                    <b className="sym">{c.symbol}</b>
                    <span className="idea-txt" title={c.why}>{c.why}</span>
                    <span className="idea-lv num">
                      {c.entry != null ? "@ " + fx(c.entry) : ""}{c.stop != null ? " · SL " + fx(c.stop) : ""}{c.target != null ? " · T " + fx(c.target) : ""}
                      {c.reward_risk != null ? " · " + c.reward_risk.toFixed(1) + "R" : ""}
                    </span>
                    {r && <span className="idea-ltp num">{fx(r.ltp)}</span>}
                  </li>
                );
              })}
            </ul>
          )}
        </Panel>

        {/* ---------------------------------------------------------------- positions */}
        <Panel className="g-pos" title="Your positions" tone="info" tag={positions.length ? positions.length + " OPEN" : "NONE"}
          right={<button className="tp-link" onClick={() => go("trades")}>manage →</button>}>
          <div className={"pnl-big num " + (pnl > 0 ? "t-ok" : pnl < 0 ? "t-bad" : "")}>{positions.length ? (pnl >= 0 ? "+₹" : "−₹") + fx(Math.abs(pnl)) : "₹0.00"}</div>
          <p className="muted-mono">unrealised, at the prices shown (not a broker statement)</p>
          {positions.length === 0 ? <p className="tp-empty">You entered no open trade. Add one under My trades after you trade in your broker app.</p> : (
            <ul className="pos">
              {positions.map((t) => {
                const span = t.stop != null && t.target != null && t.ltp != null ? Math.min(100, Math.max(0, ((t.ltp - t.stop) / (t.target - t.stop)) * 100)) : null;
                return (
                  <li key={t.id} className={DIM.has(t.status) ? "dim" : ""} onClick={() => setSel(t.symbol)}>
                    <div className="pos-top"><b className="sym">{t.symbol}</b><span className="muted-mono">{t.qty} @ {fx(t.entry)}</span><span className="spacer" />
                      <span className={"num " + ((t.pnl ?? 0) >= 0 ? "t-ok" : "t-bad")}>{t.pnl == null ? "n/a" : (t.pnl >= 0 ? "+" : "−") + fx(Math.abs(t.pnl))}</span></div>
                    {span != null && (
                      <div className="sl-tg" title="where the price sits between your stop (left) and target (right)">
                        <span className="t-bad">SL {fx(t.stop)}</span><div className="sl-track"><i style={{ left: span + "%" }} /></div><span className="t-ok">T {fx(t.target)}</span>
                      </div>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
        </Panel>

        {/* ---------------------------------------------------------------- decision trace */}
        <Panel className="g-trace" title="Decision trace" tone="warn" tag={lost ? "PAUSED" : "LIVE LOG"}>
          {trace.length === 0 ? <p className="tp-empty">Breakout changes, stop and target touches, alerts and scheduler runs appear here.</p> : (
            <ol className="trace">
              {trace.map((t, i) => (
                <li key={t.key} className={i === 0 ? "newest" : ""}>
                  <span className="tr-t">{clock(t.at)}</span>
                  <span className={"tr-k t-" + t.tone}>{t.tag.slice(0, 8)}</span>
                  <span className="tr-x">{t.text}</span>
                </li>
              ))}
            </ol>
          )}
        </Panel>
      </div>
    </section>
  );
}

export function Ticker({ snap, lost }: { snap: LiveSnap | null; lost: boolean }) {
  if (!snap || snap.rows.length === 0) return null;
  const items = snap.rows.map((r) => (
    <span key={r.symbol} className={"tk-item" + (DIM.has(lost ? "STALE" : r.status) ? " dim" : "")}>
      <b>{r.symbol}</b> <span className="num">{fx(r.ltp)}</span>{" "}
      <span className={"num " + ((r.change_pct ?? 0) >= 0 ? "t-ok" : "t-bad")}>{(r.change_pct ?? 0) >= 0 ? "▲" : "▼"} {pct(r.change_pct)}</span>
      {r.breakout === "closed_above" && <span className="t-ok"> · CLOSED &gt; OR</span>}
    </span>
  ));
  const live = !lost && snap.rows.some((r) => r.status === "LIVE");
  return (
    <div className="ticker" aria-hidden="true">
      <span className={"tk-pill " + (live ? "on" : snap.mode === "demo" ? "demo" : "off")}>● {live ? "LIVE FEED" : snap.mode === "demo" ? "DEMO FEED" : lost ? "NO STREAM" : snap.phase === "open" ? "DELAYED FEED" : "MARKET CLOSED"}</span>
      <div className="tk-track"><div className="tk-run"><span className="tk-half">{items}</span><span className="tk-half">{items}</span></div></div>
    </div>
  );
}
