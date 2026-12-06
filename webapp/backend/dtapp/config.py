"""Settings come from environment variables only. Secrets never leave this process."""
import dataclasses
import os

TRUE = ("1", "true", "yes", "on")


def _int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return int(default)


@dataclasses.dataclass
class Settings:
    demo: bool = False
    host: str = "127.0.0.1"
    port: int = 8000
    db_path: str = ""
    allowed_origins: tuple = ("http://127.0.0.1:5173", "http://localhost:5173")
    or_minutes: int = 15
    orb_grace_min: int = 5          # after the range's last bar closes (09:30) -> first ORB run 09:35
    scan_interval_min: int = 15
    news_interval_min: int = 10
    monitor_interval_min: int = 5
    max_data_age_min: int = 25      # delayed feed: a 5m bar's close plus ~15 min delay plus grace
    news_max_age_hours: int = 24
    watchlist: tuple = ()
    trader_config: str = "trader/config.json"
    market_provider: str = "yahoo"   # yahoo (delayed, unofficial) | angel (Angel One candles) | licensed (needs an adapter)
    angel_realtime: bool = False      # DT_ANGEL_REALTIME=1 only after you verified the candles keep up with the clock
    ai_provider: str = "none"        # none | anthropic | openai_compatible
    ai_model: str = ""
    ai_base_url: str = ""
    ai_api_key: str = dataclasses.field(default="", repr=False)
    demo_now: str = "2026-11-03 10:30"
    min_price: float = 50.0
    min_volume: int = 500000
    nse_announcements: bool = False   # NSE's JSON endpoint is undocumented; opt in knowingly

    def public(self):
        """What the UI may see: never a key."""
        d = dataclasses.asdict(self)
        d.pop("ai_api_key", None)
        d["ai_configured"] = bool(self.ai_provider != "none" and self.ai_api_key and self.ai_model)
        return d


def load():
    demo = os.environ.get("DT_DEMO", "").lower() in TRUE
    s = Settings(
        demo=demo,
        host=os.environ.get("DT_HOST", "127.0.0.1"),
        port=_int("DT_PORT", 8000),
        or_minutes=_int("DT_OR_MINUTES", 15),
        orb_grace_min=_int("DT_ORB_GRACE_MIN", 5),
        scan_interval_min=max(5, _int("DT_SCAN_INTERVAL_MIN", 15)),
        news_interval_min=max(5, _int("DT_NEWS_INTERVAL_MIN", 10)),
        monitor_interval_min=max(1, _int("DT_MONITOR_INTERVAL_MIN", 5)),
        max_data_age_min=_int("DT_MAX_DATA_AGE_MIN", 25),
        news_max_age_hours=_int("DT_NEWS_MAX_AGE_HOURS", 24),
        trader_config=os.environ.get("TRADER_CONFIG", "trader/config.json"),
        market_provider=os.environ.get("MARKET_PROVIDER", "yahoo").lower(),
        ai_provider=os.environ.get("AI_PROVIDER", "").lower(),
        ai_model=os.environ.get("AI_MODEL") or os.environ.get("ANTHROPIC_MODEL", ""),
        ai_base_url=os.environ.get("AI_BASE_URL") or os.environ.get("ANTHROPIC_BASE_URL", ""),
        ai_api_key=os.environ.get("AI_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN") or os.environ.get("ANTHROPIC_API_KEY", ""),
        demo_now=os.environ.get("DT_DEMO_NOW", "2026-11-03 10:30"),
        min_price=float(os.environ.get("DT_MIN_PRICE", "50")),
        min_volume=_int("DT_MIN_VOLUME", 500000),
        nse_announcements=os.environ.get("DT_NSE_ANNOUNCEMENTS", "").lower() in TRUE,
        angel_realtime=os.environ.get("DT_ANGEL_REALTIME", "").lower() in TRUE,
    )
    if s.ai_provider in ("", "none"):   # a key, model and Anthropic-style variables mean an Anthropic-compatible endpoint
        s.ai_provider = "anthropic" if (s.ai_api_key and s.ai_model and os.environ.get("ANTHROPIC_AUTH_TOKEN")) else "none"
    origins = os.environ.get("DT_ALLOWED_ORIGINS")
    if origins:
        s.allowed_origins = tuple(o.strip() for o in origins.split(",") if o.strip())
    wl = os.environ.get("DT_WATCHLIST", "")
    s.watchlist = tuple(x.strip().upper() for x in wl.split(",") if x.strip())
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    default_db = os.path.join(root, "data", "demo.sqlite" if demo else "app.sqlite")
    s.db_path = os.environ.get("DT_DB", default_db)
    if s.host not in ("127.0.0.1", "localhost", "::1") and os.environ.get("DT_ALLOW_REMOTE") != "1":
        raise SystemExit("DT_HOST must be localhost: this app has no login. Set DT_ALLOW_REMOTE=1 only behind "
                         "your own authenticated reverse proxy.")
    return s
