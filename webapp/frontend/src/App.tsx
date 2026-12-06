import { useCallback, useEffect, useState } from "react";
import { loadDashboard, post } from "./api";
import { clock } from "./format";
import { TOUR, type Lang } from "./i18n";
import Tour from "./Tour";
import { Badge, Pill, Toasts } from "./ui";
import type { Dashboard } from "./types";
import Candidates from "./views/Candidates";
import { countStates, type ViewProps } from "./views/common";
import Discovery from "./views/Discovery";
import News from "./views/News";
import Overview from "./views/Overview";
import Scans from "./views/Scans";
import System from "./views/System";
import Trades from "./views/Trades";
import Live, { Ticker } from "./views/Live";
import { useLive } from "./live";

// Every string from the backend is rendered as a React text node, which escapes it.
// No raw-HTML injection API is used anywhere in this app.

const TABS = [
  { id: "live", label: "Live desk", icon: "⚡" },
  { id: "overview", label: "Overview", icon: "◎" },
  { id: "candidates", label: "Ideas", icon: "✔" },
  { id: "discovery", label: "Discovery", icon: "🔭" },
  { id: "scans", label: "Scans", icon: "📡" },
  { id: "news", label: "News", icon: "📰" },
  { id: "trades", label: "My trades", icon: "💼" },
  { id: "system", label: "System", icon: "🩺" },
] as const;
type TabId = (typeof TABS)[number]["id"];

const store = {
  get(k: string): string | null { try { return window.localStorage.getItem(k); } catch { return null; } },
  set(k: string, v: string) { try { window.localStorage.setItem(k, v); } catch { /* private mode: the app works without it */ } },
};

function parseHash(): { tab: TabId; tour: number | null; noTour: boolean; news: number | null; lang: Lang | null; theme: "light" | "dark" | null } {
  const [path, q] = window.location.hash.replace(/^#\/?/, "").split("?");
  const tab = (TABS.find((t) => t.id === path)?.id ?? "live") as TabId;
  const n = new URLSearchParams(q ?? "").get("tour");
  const tour = n !== null && /^\d+$/.test(n) && Number(n) < TOUR.length ? Number(n) : null;
  const nid = new URLSearchParams(q ?? "").get("news");
  const qs = new URLSearchParams(q ?? "");
  const lg = qs.get("lang");
  const th = qs.get("theme");
  return { tab, tour, noTour: n === "off", news: nid !== null && /^\d+$/.test(nid) ? Number(nid) : null,
    lang: lg === "gu" || lg === "en" ? lg : null, theme: th === "light" || th === "dark" ? th : null };
}

export default function App() {
  const init = parseHash();
  const [d, setD] = useState<Dashboard | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [tab, setTab] = useState<TabId>(init.tab);
  const [lang, setLang] = useState<Lang>(init.lang ?? (store.get("dt_lang") === "gu" ? "gu" : "en"));
  const [theme, setTheme] = useState<"light" | "dark">(
    init.theme ?? (store.get("dt_theme") as "light" | "dark" | null) ?? "dark");
  const [tour, setTour] = useState<number | null>(init.tour);
  const [selNews, setSelNews] = useState<number | null>(init.news);
  const [toasts, setToasts] = useState<{ id: number; ok: boolean; text: string }[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [updated, setUpdated] = useState("");
  const live = useLive();
  const streamLost = !live.connected || (live.snap != null && live.receivedAt > 0 && Date.now() - live.receivedAt > (live.snap.interval_s * 3 + 5) * 1000);

  useEffect(() => { document.documentElement.dataset.theme = theme; store.set("dt_theme", theme); }, [theme]);
  useEffect(() => { store.set("dt_lang", lang); }, [lang]);

  const toast = useCallback((ok: boolean, text: string) => {
    const id = Date.now() + Math.random();
    setToasts((x) => [...x.slice(-3), { id, ok, text }]);
    setTimeout(() => setToasts((x) => x.filter((i) => i.id !== id)), 8000);
  }, []);

  const refresh = useCallback(async () => {
    try {
      setD(await loadDashboard());
      setErr(null);
      setUpdated(clock(new Date().toISOString()));
    } catch (e) {
      setErr(e instanceof Error ? e.message : "cannot reach the backend");
    }
  }, []);

  useEffect(() => { refresh(); const h = setInterval(refresh, 20000); return () => clearInterval(h); }, [refresh]);

  // First visit: open the tour once the data is on screen.
  useEffect(() => {
    if (d && init.tour === null && !init.noTour && store.get("dt_tour_done_v1") === null) setTour(0);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [d !== null]);

  const goTab = useCallback((t: string) => {
    const id = (TABS.find((x) => x.id === t)?.id ?? "live") as TabId;
    setTab(id);
    window.history.replaceState(null, "", "#/" + id);
    window.scrollTo({ top: 0 });
  }, []);

  useEffect(() => {
    const onHash = () => { const p = parseHash(); setTab(p.tab); if (p.tour !== null) setTour(p.tour); };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  const setStep = useCallback((n: number) => {
    setTour(n);
    const target = TOUR[n].tab;
    if (target) goTab(target);
  }, [goTab]);
  const closeTour = useCallback(() => { setTour(null); store.set("dt_tour_done_v1", "1"); }, []);

  const run = useCallback(async (job: string, label: string) => {
    setBusy(job);
    const r = await post("/api/refresh/" + job);
    toast(r.ok, label + (r.ok ? " refreshed" : ": " + r.message));
    setBusy(null);
    await refresh();
  }, [refresh, toast]);

  if (!d) {
    return (
      <main className="boot">
        <h1>NSE Day-Trade Desk</h1>
        <p role={err ? "alert" : "status"}>{err ? "The backend is not reachable: " + err + ". Start it with webapp/dev.sh." : "Loading..."}</p>
      </main>
    );
  }

  const counts = countStates(d.candidates);
  const waitingAi = d.news.filter((n) => n.analysis.status === "pending").length;
  const issues = d.providers.filter((p) => ["UNAVAILABLE", "STALE", "PARTIAL"].includes(String(p.status).toUpperCase())).length;
  const badge: Record<string, number> = { candidates: counts["CANDIDATE"] + counts["CONDITIONAL"], news: waitingAi, trades: d.alerts.length, system: issues };

  const props: ViewProps = { d, lang, go: goTab, run, busy, selNews, setSelNews, toast, refresh };
  const view = {
    live: <Live {...props} live={live} theme={theme} />,
    overview: <Overview {...props} />, candidates: <Candidates {...props} />, discovery: <Discovery {...props} />, scans: <Scans {...props} />,
    news: <News {...props} />, trades: <Trades {...props} />, system: <System {...props} />,
  }[tab];
  const open = d.market.phase === "open";

  return (
    <div className="app">
      {d.mode === "demo" && <div className="demo-ribbon" role="note">◆ DEMO MODE: sample data at a fixed time. Nothing here is the real market.</div>}
      <header className="topbar">
        <div className="brand">
          <h1>NSE Day-Trade Desk</h1>
          <Badge status={d.mode === "demo" ? "DEMO" : "DELAYED"} />
        </div>
        <div className="topbar-right">
          <span className="clock" title="Server clock (IST)">{clock(d.now_ist)} IST</span>
          <Pill tone={open ? "ok" : "muted"} icon={open ? "●" : "○"}>NSE {d.market.phase.replace("-", " ")}</Pill>
          <button className="icon-btn" onClick={() => setLang(lang === "en" ? "gu" : "en")} aria-label="Switch language for help text">{lang === "en" ? "ગુજ" : "EN"}</button>
          <button className="icon-btn" onClick={() => setTheme(theme === "dark" ? "light" : "dark")} aria-label={"Switch to " + (theme === "dark" ? "light" : "dark") + " theme"}>{theme === "dark" ? "☀" : "☾"}</button>
          <button className="icon-btn" onClick={() => setStep(0)} aria-label="Open the guided tour">?</button>
        </div>
      </header>

      <Ticker snap={live.snap} lost={streamLost} />

      <nav className="nav" aria-label="Sections">
        {TABS.map((t) => (
          <button key={t.id} className={"nav-item" + (tab === t.id ? " on" : "")} aria-current={tab === t.id ? "page" : undefined} onClick={() => goTab(t.id)}>
            <span className="nav-icon" aria-hidden="true">{t.icon}</span>
            <span className="nav-label">{t.label}</span>
            {badge[t.id] ? <span className={"nav-badge" + (t.id === "system" ? " warn" : "")}>{badge[t.id]}</span> : null}
          </button>
        ))}
      </nav>

      <main id="content" className={"content" + (tab === "live" ? " wide" : "") + (tour !== null && TOUR[tour].tab === tab ? " tour-focus" : "")}>
        {err && <p className="callout tone-warn" role="alert">⚠ Cannot reach the backend now ({err}). Showing the last data received.</p>}
        {view}
        <footer className="foot">
          Screen updated {updated} IST: that is the page, not the data feed. {d.disclaimer}
        </footer>
      </main>

      <Toasts items={toasts} />
      {tour !== null && <Tour step={tour} lang={lang} setLang={setLang} setStep={setStep} onClose={closeTour} />}
    </div>
  );
}
