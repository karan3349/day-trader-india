import { useState } from "react";
import { post } from "../api";
import { Badge, Empty, Pill, SectionHeader, Stat } from "../ui";
import { clock, num, rs, when } from "../format";
import type { ViewProps } from "./common";

function TradeForm({ onDone }: { onDone: (ok: boolean, text: string) => void }) {
  const empty = { symbol: "", entry_price: "", qty: "", stop: "", target: "" };
  const [f, setF] = useState(empty);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    const r = await post("/api/trades", { ...f, symbol: f.symbol.toUpperCase() });
    onDone(r.ok, r.message);
    if (r.ok) setF(empty);
  };
  const field = (k: keyof typeof f, label: string, hint: string, required: boolean) => (
    <label>
      <span>{label}</span>
      <input value={f[k]} onChange={(e) => setF({ ...f, [k]: e.target.value })} required={required} inputMode={k === "symbol" ? "text" : "decimal"} placeholder={hint} autoComplete="off" />
    </label>
  );
  return (
    <form onSubmit={submit} className="panel form">
      <h3>Record a trade you took</h3>
      <p className="muted-text">This only saves it here so the desk can watch it. It does not contact any broker.</p>
      <div className="form-grid">
        {field("symbol", "Stock", "e.g. SBIN", true)}{field("entry_price", "Your buy price", "e.g. 985.50", true)}{field("qty", "Quantity", "e.g. 10", true)}
        {field("stop", "Stop (optional)", "price", false)}{field("target", "Target (optional)", "price", false)}
      </div>
      <button className="btn primary" type="submit">Save my trade</button>
    </form>
  );
}

export default function Trades({ d, lang, toast, refresh }: ViewProps) {
  const totalPnl = d.trades.reduce((s, t) => s + (t.pnl ?? 0), 0);
  return (
    <section aria-labelledby="h-trades">
      <SectionHeader id="trades" title="My trades and alerts" subtitle="Trades you entered yourself, watched against your stop and target." lang={lang} />
      <div className="stat-grid small">
        <Stat label="Open trades" value={d.trades.length} />
        <Stat label="Total P&L (paper view)" value={rs(totalPnl)} tone={totalPnl > 0 ? "ok" : totalPnl < 0 ? "bad" : "muted"} hint="latest delayed price" />
        <Stat label="Alerts" value={d.alerts.length} tone={d.alerts.length ? "warn" : "muted"} />
      </div>

      <h3>Open trades</h3>
      {d.trades.length === 0 ? <Empty title="No open trades">When you buy something in your broker app, record it below and the desk will watch it.</Empty> : (
        <div className="idea-grid">
          {d.trades.map((t) => (
            <article key={t.id} className="idea tone-bar-muted">
              <header className="idea-head"><h4>{t.symbol} <small>x {t.qty}</small></h4><Badge status={t.data_status} /></header>
              <dl className="levels">
                <div><dt>Your entry</dt><dd>{rs(t.entry_price)}</dd></div>
                <div><dt>Latest price</dt><dd>{rs(t.price)}</dd></div>
                <div><dt>P&amp;L</dt><dd>{t.pnl == null ? "n/a" : rs(t.pnl) + " (" + num(t.pnl_pct) + "%)"}</dd></div>
                <div><dt>Stop</dt><dd>{rs(t.stop)}</dd></div>
                <div><dt>Target</dt><dd>{rs(t.target)}</dd></div>
              </dl>
              <p className="muted-text">Price as of {clock(t.as_of)} IST · stop is {t.to_stop_pct == null ? "n/a" : num(t.to_stop_pct) + "% below"} · target is {t.to_target_pct == null ? "n/a" : num(t.to_target_pct) + "% away"}</p>
              {t.warnings.map((w, i) => <p key={i} className="callout tone-warn">⚠ {w}</p>)}
              <button className="btn" onClick={async () => { const r = await post("/api/trades/" + t.id + "/close"); toast(r.ok, r.message); await refresh(); }}>Mark closed (here only)</button>
            </article>
          ))}
        </div>
      )}

      <TradeForm onDone={async (ok, text) => { toast(ok, text); await refresh(); }} />

      <h3>Alerts</h3>
      <p className="callout tone-muted">An alert means the <b>price</b> crossed your stop or target. It is <b>not</b> proof that an order was filled: check your broker app.</p>
      {d.alerts.length === 0 ? <p className="muted-text">No alerts.</p> : (
        <ul className="plain-list">
          {d.alerts.map((a) => (
            <li key={a.id}><Pill tone={a.severity === "high" ? "bad" : a.severity === "warn" ? "warn" : "info"}>{a.severity}</Pill> <b>{a.symbol}</b> {a.message} <span className="muted-text">{when(a.created_at)}</span></li>
          ))}
        </ul>
      )}
    </section>
  );
}
