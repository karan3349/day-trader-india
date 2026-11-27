import type { Card } from "../types";
import { Badge, Empty, Pill, SectionHeader } from "../ui";
import { clock, num, rs } from "../format";
import { groupReasons, STATE_META, STATE_ORDER, impactLabel, type ViewProps } from "./common";

function IdeaCard({ c, openNews }: { c: Card; openNews: () => void }) {
  const meta = STATE_META[c.state] ?? STATE_META["NO TRADE"];
  const impact = impactLabel(c.news.impact);
  return (
    <article className={"idea tone-bar-" + meta.tone} aria-label={c.symbol + " " + c.state}>
      <header className="idea-head">
        <h4>{c.symbol} <small>NSE</small></h4>
        <Pill tone={meta.tone} icon={meta.icon}>{c.state}</Pill>
      </header>
      <p className="idea-why">{c.why}</p>

      {c.condition && <p className="callout tone-info"><b>Before it is valid:</b> {c.condition}</p>}

      {c.entry != null && (
        <dl className="levels">
          <div><dt>Entry</dt><dd>{rs(c.entry)}</dd></div>
          <div><dt>Stop</dt><dd>{rs(c.stop)}</dd></div>
          <div><dt>Target</dt><dd>{rs(c.target)}</dd></div>
          <div><dt>Reward : risk</dt><dd>{num(c.reward_risk)}</dd></div>
          <div><dt>Quantity</dt><dd>{c.qty ?? "n/a"}</dd></div>
        </dl>
      )}
      {c.risk && (
        <p className={"callout " + (c.risk.verdict === "PASS" ? "tone-ok" : "tone-bad")}>
          <b>{c.risk.verdict === "PASS" ? "✓ Risk check passed" : "✕ Risk check blocked it"}</b>
          {c.risk.reasons.length > 0 && <> · {c.risk.reasons.join("; ")}</>}
        </p>
      )}

      <p className="idea-meta">
        {c.data && <><Badge status={c.data.status} /> price as of {clock(c.data.as_of)} IST · </>}
        <Pill tone={impact.tone}>{impact.text}</Pill>
      </p>
      <p className="idea-news">
        <button className="link" onClick={openNews}>{c.news.headline}</button>
        <span className="muted-text"> · {c.news.kind === "filing" ? "official disclosure" : "secondary headline"} · {c.news.source_name}</span>
      </p>

      <details className="more">
        <summary>More details</summary>
        {c.setup && <p><b>Setup:</b> {c.setup}</p>}
        {c.market_response && <p><b>Has the market reacted?</b> {c.market_response.reacted}. {c.market_response.basis}</p>}
        {c.invalidation && c.invalidation.length > 0 && <><b>What would invalidate it</b><ul>{c.invalidation.map((x, i) => <li key={i}>{x}</li>)}</ul></>}
        {c.uncertainties.length > 0 && <><b>Key uncertainties</b><ul>{c.uncertainties.map((x, i) => <li key={i}>{x}</li>)}</ul></>}
        <p className="fine">{c.disclaimer}</p>
      </details>
    </article>
  );
}

export default function Candidates({ d, lang, go, setSelNews }: ViewProps) {
  const open = (c: Card) => {
    const n = d.news.find((x) => x.headline === c.news.headline);
    if (n) setSelNews(n.id);
    go("news");
  };
  const by = (s: string) => d.candidates.filter((c) => c.state === s);
  const noTrade = by("NO TRADE");
  const actionable = STATE_ORDER.filter((s) => s !== "NO TRADE" && by(s).length > 0);

  return (
    <section aria-labelledby="h-candidates">
      <SectionHeader id="candidates" title="Trade ideas" subtitle="Ideas that matched fresh news, a price move and a risk check." lang={lang} />
      <p className="callout tone-muted">An idea needs <b>fresh news</b>, a <b>price breakout</b> and a <b>passed risk check</b>. News alone is never enough, and nothing here places an order.</p>

      {d.candidates.length === 0 && (
        <Empty title="No ideas yet">No news item has matched a watched stock. Open <button className="link" onClick={() => go("news")}>News</button> and refresh it.</Empty>
      )}
      {d.candidates.length > 0 && actionable.length === 0 && (
        <Empty title="Nothing is ready, and that is fine">All {noTrade.length} ideas are on hold. The reasons are listed below, so you can see the desk is not just silent.</Empty>
      )}

      {actionable.map((s) => (
        <div key={s} className="group">
          <h3 className="group-title"><span aria-hidden="true">{STATE_META[s].icon}</span> {s} <span className="count">{by(s).length}</span></h3>
          <p className="muted-text">{STATE_META[s].plain}</p>
          <div className="idea-grid">{by(s).map((c) => <IdeaCard key={c.key} c={c} openNews={() => open(c)} />)}</div>
        </div>
      ))}

      {noTrade.length > 0 && (
        <div className="group">
          <h3 className="group-title"><span aria-hidden="true">⊘</span> NO TRADE <span className="count">{noTrade.length}</span></h3>
          <p className="muted-text">{STATE_META["NO TRADE"].plain} Grouped by reason so it is easy to scan.</p>
          {groupReasons(noTrade).map((g) => (
            <details key={g.reason} className="panel reason">
              <summary><b>{g.reason}</b> <span className="count">{g.cards.length}</span></summary>
              <ul className="plain-list">
                {g.cards.map((c) => (
                  <li key={c.key}>
                    <b>{c.symbol}</b> <button className="link" onClick={() => open(c)}>{c.news.headline}</button>
                  </li>
                ))}
              </ul>
            </details>
          ))}
        </div>
      )}
    </section>
  );
}
