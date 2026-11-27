import { useEffect, useState } from "react";
import type { NewsItem } from "../types";
import { Badge, Empty, Pill, SectionHeader } from "../ui";
import { ago, when } from "../format";
import { impactLabel, type ViewProps } from "./common";

type Filter = "all" | "official" | "analysed" | "waiting";

function analysisChip(n: NewsItem) {
  if (n.analysis.status === "ok") {
    const i = impactLabel(n.analysis.data?.impact);
    return <Pill tone={i.tone}>{i.text}</Pill>;
  }
  if (n.analysis.status === "pending") return <Pill tone="info" icon="…">waiting for analysis</Pill>;
  return <Pill tone="muted" icon="–">analysis not available</Pill>;
}

function List({ title, items }: { title: string; items: string[] }) {
  if (items.length === 0) return null;
  return <><h4>{title}</h4><ul>{items.map((x, i) => <li key={i}>{x}</li>)}</ul></>;
}

function Reader({ item, now }: { item: NewsItem | null; now: string }) {
  if (!item) return <div className="panel reader"><h3>Why this may matter</h3><Empty title="Pick a headline">Choose one on the left. You will see what is a fact, what is only inference, and what could prove it wrong.</Empty></div>;
  const a = item.analysis;
  const d = a.data;
  return (
    <div className="panel reader" id="reader" aria-live="polite">
      <h3>Why this may matter</h3>
      <p className="reader-title">{item.headline}</p>
      <p className="muted-text">
        {item.kind === "filing" ? "Official disclosure" : "Secondary headline"} · {item.source_name} · published {when(item.published_at)} ({ago(item.published_at, now)}) · stocks: {item.symbols.join(", ") || "none identified"} · link confidence {item.mapping_confidence}
      </p>
      {!d ? (
        <p className="callout tone-warn">{a.status === "pending" ? "Waiting for the analysis to be written." : (a.message ?? "AI analysis unavailable")}</p>
      ) : (
        <>
          <p className="callout tone-muted">
            <b>Reading:</b> {impactLabel(d.impact).text} · <b>Type:</b> {d.event_category.replace("_", " ")} · <b>Horizon:</b> {d.time_horizon.value} ({d.time_horizon.why}) · <b>Status:</b> {d.confirmation}
          </p>
          <div className="reader-cols">
            <div className="fact-box"><List title="Facts (stated in the text)" items={d.facts} /></div>
            <div className="infer-box"><List title="Inference (our reasoning, not fact)" items={d.inference} /></div>
          </div>
          <List title="Evidence" items={d.evidence} />
          <List title="Counterpoints" items={d.counterpoints} />
          <List title="Uncertainty" items={d.uncertainty} />
          <List title="What would prove this wrong" items={d.invalidation} />
          {d.market_reaction && (
            <p className="callout tone-muted"><b>Has the market reacted?</b> {d.market_reaction.reacted}. {d.market_reaction.basis} <Badge status={d.market_reaction.data_status} /></p>
          )}
          <p className="fine">Written by {a.model || "unknown"}. An interpretation of the text, not a prediction or advice.</p>
        </>
      )}
      <h4>Sources</h4>
      <ul>{item.sources.map((s, i) => <li key={i}><a href={s.url} target="_blank" rel="noopener noreferrer nofollow">{s.source_name}</a></li>)}</ul>
    </div>
  );
}

export default function News({ d, lang, run, busy, selNews, setSelNews }: ViewProps) {
  const [f, setF] = useState<Filter>("all");
  const items = d.news.filter((n) => f === "all" || (f === "official" && n.kind === "filing") || (f === "analysed" && n.analysis.status === "ok") || (f === "waiting" && n.analysis.status === "pending"));
  const sel = d.news.find((n) => n.id === selNews) ?? null;
  useEffect(() => {
    if (selNews != null && window.matchMedia("(max-width: 959px)").matches) document.getElementById("reader")?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, [selNews]);
  const chip = (k: Filter, label: string, n: number) => (
    <button key={k} className={"chip" + (f === k ? " on" : "")} aria-pressed={f === k} onClick={() => setF(k)}>{label} <span className="count">{n}</span></button>
  );
  const count = (fn: (n: NewsItem) => boolean) => d.news.filter(fn).length;
  return (
    <section aria-labelledby="h-news">
      <SectionHeader id="news" title="News" subtitle="Headlines and filings, each with its source, time and analysis." lang={lang}
        actions={<button className="btn" disabled={busy !== null} onClick={() => run("news", "News")}>{busy === "news" ? "Running..." : "Refresh news"}</button>} />
      <div className="chips" role="group" aria-label="Filter news">
        {chip("all", "All", d.news.length)}{chip("official", "Official", count((n) => n.kind === "filing"))}
        {chip("analysed", "Analysed", count((n) => n.analysis.status === "ok"))}{chip("waiting", "Waiting", count((n) => n.analysis.status === "pending"))}
      </div>
      {d.news.length === 0 ? (
        <Empty title="No news stored">If a feed failed, System shows "feed unavailable": that is a problem with the feed, not proof that there is no news.</Empty>
      ) : (
        <div className="split">
          <ul className="news-list">
            {items.map((n) => (
              <li key={n.id}>
                <button className={"news-row" + (selNews === n.id ? " sel" : "")} onClick={() => setSelNews(n.id)} aria-current={selNews === n.id}>
                  <span className="news-title">{n.headline}</span>
                  <span className="news-meta">
                    {n.kind === "filing" ? <Pill tone="info" icon="★">official</Pill> : null} {n.symbols.join(", ")} · {ago(n.published_at, d.now_ist)} · {n.source_name} {analysisChip(n)}
                  </span>
                </button>
              </li>
            ))}
            {items.length === 0 && <li className="muted-text">Nothing in this filter.</li>}
          </ul>
          <Reader item={sel} now={d.now_ist} />
        </div>
      )}
    </section>
  );
}
