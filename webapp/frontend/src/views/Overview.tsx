import { Badge, Pill, SectionHeader, Stat } from "../ui";
import { ago, clock, plural } from "../format";
import { countStates, groupReasons, STATE_META, STATE_ORDER, type ViewProps } from "./common";

export default function Overview({ d, lang, go, run, busy }: ViewProps) {
  const counts = countStates(d.candidates);
  const ready = counts["CANDIDATE"];
  const waiting = counts["CONDITIONAL"];
  const closed = d.market.phase !== "open";
  const pendingAi = d.news.filter((n) => n.analysis.status === "pending").length;
  const badFeeds = d.providers.filter((p) => ["UNAVAILABLE", "STALE", "PARTIAL"].includes(String(p.status).toUpperCase()));
  const noTrade = d.candidates.filter((c) => c.state === "NO TRADE");
  const reg = d.discovery?.regime;
  const go8 = d.discovery?.picks.length ?? 0;
  const topReason = noTrade.length ? groupReasons(noTrade)[0] : null;

  let headline: string;
  let tone: "ok" | "info" | "muted" = "muted";
  if (ready > 0) {
    headline = plural(ready, "trade idea matches", "trade ideas match") + " every rule right now";
    tone = "ok";
  } else if (waiting > 0) {
    headline = "No trade is ready. " + plural(waiting, "idea is", "ideas are") + " waiting for a price trigger";
    tone = "info";
  } else {
    headline = "No trade idea is ready right now";
  }

  const attention: { key: string; tone: "bad" | "warn" | "info"; text: string; tab: string }[] = [];
  for (const p of badFeeds) attention.push({ key: "p" + p.name, tone: String(p.status).toUpperCase() === "PARTIAL" ? "warn" : "bad", text: p.name + ": " + (p.detail || p.status), tab: "system" });
  if (pendingAi > 0) attention.push({ key: "ai", tone: "info", text: plural(pendingAi, "news item is", "news items are") + " waiting for an analysis", tab: "news" });
  if (d.alerts.length > 0) attention.push({ key: "al", tone: "warn", text: plural(d.alerts.length, "alert") + " on your trades", tab: "trades" });
  for (const t of d.trades) if (t.warnings.length) attention.push({ key: "t" + t.id, tone: "warn", text: t.symbol + ": " + t.warnings[0], tab: "trades" });

  const refreshAll = async () => {
    await run("news", "News");
    await run("orb_scan", "ORB scan");
    await run("monitor", "Trade monitor");
  };

  return (
    <section aria-labelledby="h-overview">
      <SectionHeader id="overview" title="Overview" subtitle="Today at a glance, in plain words." lang={lang}
        actions={<button className="btn primary" disabled={busy !== null} onClick={refreshAll}>{busy ? "Refreshing..." : "Refresh now"}</button>} />

      <div className={"hero tone-bar-" + tone}>
        <p className="hero-kicker">{closed ? "NSE is " + d.market.phase.replace("-", " ") : "NSE is open"} · {clock(d.now_ist)} IST</p>
        <h3 className="hero-title">{headline}</h3>
        {topReason && ready === 0 && (
          <p className="hero-sub">Most common reason: {topReason.reason.toLowerCase()} ({topReason.cards.length} of {noTrade.length}). That is normal and safe: the desk would rather show nothing than a weak idea.</p>
        )}
        <p className="hero-sub">Prices are <Badge status={d.mode === "demo" ? "DEMO" : "DELAYED"} /> {d.mode === "demo" ? "sample data replayed at a fixed time, not the real market." : "about 15 minutes late (Yahoo is never real-time)."}</p>
      </div>

      <div className="stat-grid">
        <Stat label="Nifty trend" tone={reg?.trend.label.includes("BULL") ? "ok" : reg?.trend.label.includes("BEAR") ? "bad" : "muted"}
          value={reg ? reg.trend.label.replace("_", " ") : "n/a"} hint={reg ? "Volatility " + reg.volatility.label.toLowerCase() : "run Discovery"} onClick={() => go("discovery")} />
        <Stat label="Ideas to review" tone={ready ? "ok" : "muted"} value={ready + waiting} hint={ready + " ready, " + waiting + " waiting"} onClick={() => go("candidates")} />
        <Stat label="Reading list" tone="info" value={go8} hint="stocks scoring 6+ of 8" onClick={() => go("discovery")} />
        <Stat label="Data health" tone={badFeeds.length ? "warn" : "ok"} value={badFeeds.length ? badFeeds.length + " issue" + (badFeeds.length > 1 ? "s" : "") : "All sources OK"}
          hint={"checked " + ago(d.providers[0]?.updated_at, d.now_ist)} onClick={() => go("system")} />
      </div>

      <div className="two-col">
        <div className="panel">
          <h3>Needs your attention</h3>
          {attention.length === 0 ? <p className="muted-text">Nothing needs your attention.</p> : (
            <ul className="attention">
              {attention.map((a) => (
                <li key={a.key}>
                  <Pill tone={a.tone} icon={a.tone === "bad" ? "✕" : a.tone === "warn" ? "▲" : "ℹ"}>{a.tone === "bad" ? "Problem" : a.tone === "warn" ? "Check" : "Info"}</Pill>
                  <span>{a.text}</span>
                  <button className="link" onClick={() => go(a.tab)}>Open</button>
                </li>
              ))}
            </ul>
          )}
        </div>
        <div className="panel">
          <h3>How the desk works</h3>
          <ol className="flow">
            <li><button className="link" onClick={() => go("discovery")}><b>1. Discovery</b></button><span>Morning reading list from the Nifty trend and a score.</span></li>
            <li><button className="link" onClick={() => go("news")}><b>2. News</b></button><span>Headlines, each explained with facts and doubts.</span></li>
            <li><button className="link" onClick={() => go("candidates")}><b>3. Ideas</b></button><span>Only if news, price and risk all agree.</span></li>
            <li><button className="link" onClick={() => go("trades")}><b>4. Your trades</b></button><span>You decide and trade in your broker app; the desk watches.</span></li>
          </ol>
        </div>
      </div>

      <div className="panel">
        <h3>Idea states at a glance</h3>
        <div className="legend">
          {STATE_ORDER.map((s) => (
            <div key={s} className={"legend-item tone-bar-" + STATE_META[s].tone}>
              <b><span aria-hidden="true">{STATE_META[s].icon}</span> {s}</b> <span className="count">{counts[s]}</span>
              <span className="muted-text">{STATE_META[s].plain}</span>
            </div>
          ))}
        </div>
      </div>

      {d.banners.length > 0 && (
        <details className="panel notices">
          <summary>Notices ({d.banners.length})</summary>
          <ul>{d.banners.map((b, i) => <li key={i}>{b}</li>)}</ul>
        </details>
      )}
    </section>
  );
}
