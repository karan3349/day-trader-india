import { useEffect, useRef, useState } from "react";
import { createChart, CrosshairMode, LineStyle, type IChartApi, type IPriceLine, type ISeriesApi, type UTCTimestamp } from "lightweight-charts";
import { loadChart, fx, type ChartView, type LiveRow } from "./live";

const IST_SHIFT = 19800;               // the library draws UTC; shift so the axis reads IST
const T = (t: number) => (t + IST_SHIFT) as UTCTimestamp;

function css(name: string, fallback: string) {
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return v || fallback;
}

/** Closed 5-minute candles, the opening range, VWAP, your trade levels and the latest quote as a moving line.
 *  The chart is reloaded every minute (a new bar closes every 5); the quote line moves with every stream event. */
export default function LiveChart({ symbol, row, theme }: { symbol: string; row: LiveRow | undefined; theme: string }) {
  const box = useRef<HTMLDivElement>(null);
  const chart = useRef<IChartApi | null>(null);
  const candles = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const vol = useRef<ISeriesApi<"Histogram"> | null>(null);
  const vwap = useRef<ISeriesApi<"Line"> | null>(null);
  const lines = useRef<IPriceLine[]>([]);
  const ltpLine = useRef<IPriceLine | null>(null);
  const [view, setView] = useState<ChartView | null>(null);
  const [err, setErr] = useState<string | null>(null);

  // create once per theme
  useEffect(() => {
    if (!box.current) return;
    const up = css("--ok", "#2ee59d"), down = css("--bad", "#ff4d5e");
    const c = createChart(box.current, {
      autoSize: true,
      layout: { background: { color: "transparent" }, textColor: css("--muted", "#7f9490"), fontFamily: css("--mono", "monospace"), fontSize: 11 },
      grid: { vertLines: { color: css("--grid", "#141c20") }, horzLines: { color: css("--grid", "#141c20") } },
      rightPriceScale: { borderColor: css("--line", "#1d2a2f") },
      timeScale: { borderColor: css("--line", "#1d2a2f"), timeVisible: true, secondsVisible: false, rightOffset: 4 },
      crosshair: { mode: CrosshairMode.Normal },
    });
    candles.current = c.addCandlestickSeries({ upColor: up, downColor: down, borderUpColor: up, borderDownColor: down, wickUpColor: up, wickDownColor: down });
    vol.current = c.addHistogramSeries({ priceScaleId: "vol", priceFormat: { type: "volume" }, lastValueVisible: false, priceLineVisible: false });
    c.priceScale("vol").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    vwap.current = c.addLineSeries({ color: css("--info", "#3ad6e8"), lineWidth: 1, lastValueVisible: false, priceLineVisible: false, title: "VWAP" });
    chart.current = c;
    return () => { c.remove(); chart.current = null; candles.current = null; lines.current = []; ltpLine.current = null; };
  }, [theme]);

  // load bars for the symbol, then every 60 s
  useEffect(() => {
    let alive = true;
    const go = () => loadChart(symbol).then((v) => { if (alive) { setView(v); setErr(null); } }).catch((e) => alive && setErr(String(e.message ?? e)));
    setView(null);
    go();
    const h = setInterval(go, 60000);
    return () => { alive = false; clearInterval(h); };
  }, [symbol]);

  // draw
  useEffect(() => {
    const cs = candles.current, c = chart.current;
    if (!cs || !c || !view) return;
    const up = css("--ok", "#2ee59d"), down = css("--bad", "#ff4d5e");
    cs.setData(view.bars.map((b) => ({ time: T(b.t), open: b.o, high: b.h, low: b.l, close: b.c })));
    vol.current?.setData(view.bars.map((b) => ({ time: T(b.t), value: b.v, color: (b.c >= b.o ? up : down) + "55" })));
    vwap.current?.setData(view.vwap.map((p) => ({ time: T(p.t), value: p.v })));
    for (const l of lines.current) cs.removePriceLine(l);
    lines.current = [];
    const add = (price: number | null | undefined, color: string, title: string, style = LineStyle.Dashed) => {
      if (price != null) lines.current.push(cs.createPriceLine({ price, color, lineWidth: 1, lineStyle: style, axisLabelVisible: true, title }));
    };
    const lv = view.levels;
    add(lv?.or_high, css("--warn", "#ffb02e"), "OR high");
    add(lv?.or_low, css("--warn", "#ffb02e"), "OR low");
    add(lv?.or_mid, css("--purple", "#a78bfa"), "OR mid", LineStyle.Dotted);
    for (const t of view.trades) {
      add(t.entry_price, css("--text", "#d8e3e0"), "entry", LineStyle.Solid);
      add(t.stop, down, "stop");
      add(t.target, up, "target");
    }
    c.timeScale().fitContent();
  }, [view, theme]);

  // the latest quote as a moving line (not a candle: candles are closed 5-minute bars only)
  useEffect(() => {
    const cs = candles.current;
    if (!cs) return;
    if (ltpLine.current) { cs.removePriceLine(ltpLine.current); ltpLine.current = null; }
    if (row?.ltp != null && row.source === "quote") {
      ltpLine.current = cs.createPriceLine({ price: row.ltp, color: css("--info", "#3ad6e8"), lineWidth: 1, lineStyle: LineStyle.SparseDotted, axisLabelVisible: true, title: "LTP " + row.status });
    }
  }, [row?.ltp, row?.status, row?.source, view, theme]);

  return (
    <div className="lc">
      <div className="lc-box" ref={box} role="img" aria-label={"5-minute candle chart of " + symbol} />
      {!view && !err && <div className="lc-msg">loading {symbol}...</div>}
      {err && <div className="lc-msg bad">{err}</div>}
      {view && !view.bars.length && <div className="lc-msg">no closed 5-minute bars{view.error ? ": " + view.error : ""}</div>}
      <div className="lc-foot">
        <span><i className="sw amber" /> OR high / low</span>
        <span><i className="sw purple" /> OR mid (stop)</span>
        <span><i className="sw cyan" /> VWAP</span>
        {view?.levels?.prev_close != null && <span>prev close {fx(view.levels.prev_close)}</span>}
        <span className="spacer" />
        <span>closed bars only{view?.as_of ? " · to " + view.as_of.slice(11, 16) : ""}</span>
        <a href="https://www.tradingview.com/" target="_blank" rel="noreferrer noopener">charts: TradingView</a>
      </div>
    </div>
  );
}
