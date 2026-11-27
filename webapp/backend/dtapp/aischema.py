"""Strict validation of the AI's structured answer. Anything unexpected is rejected, never repaired."""
from .safety import clean_text, safe_url

CATEGORIES = ("earnings", "order", "regulation", "management", "fundraising", "litigation", "macro",
              "corporate_action", "product", "other")
IMPACTS = ("positive", "negative", "mixed", "unknown")
HORIZONS = ("intraday", "days", "weeks", "months", "unknown")
CONFIDENCE = ("low", "medium", "high")
CONFIRMATION = ("confirmed", "reported", "unconfirmed")
TOP_KEYS = {"facts", "inference", "event_category", "affected", "impact", "time_horizon", "evidence",
            "counterpoints", "uncertainty", "invalidation", "confirmation", "sources"}
LIST_KEYS = ("facts", "inference", "evidence", "counterpoints", "uncertainty", "invalidation")
MAX_ITEMS, MAX_LEN = 8, 400


class SchemaError(ValueError):
    pass


def _strings(doc, key, problems, required=True):
    v = doc.get(key)
    if not isinstance(v, list) or (required and not v):
        problems.append("%s must be a non-empty list of strings" % key)
        return []
    if len(v) > MAX_ITEMS or any(not isinstance(x, str) or not x.strip() or len(x) > MAX_LEN for x in v):
        problems.append("%s has an empty, non-string or over-long item (max %d items of %d chars)" % (key, MAX_ITEMS, MAX_LEN))
        return []
    return [clean_text(x, MAX_LEN) for x in v]


def validate(doc, allowed_sources):
    """-> cleaned analysis dict. Raises SchemaError listing every problem.

    allowed_sources: {url: published_at or None} the AI may cite; a URL not in it is rejected,
    so the AI cannot invent a citation. Unknown keys (probability, entry, stop, target, size...) are rejected."""
    if not isinstance(doc, dict):
        raise SchemaError("the analysis is not a JSON object")
    problems = []
    extra = sorted(set(doc) - TOP_KEYS)
    if extra:
        problems.append("unsupported field(s): %s" % ", ".join(str(k) for k in extra))
    out = {}
    for k in LIST_KEYS:
        out[k] = _strings(doc, k, problems, required=k in ("facts", "uncertainty", "invalidation"))
    if doc.get("event_category") not in CATEGORIES:
        problems.append("event_category must be one of %s" % ", ".join(CATEGORIES))
    out["event_category"] = doc.get("event_category")
    if doc.get("impact") not in IMPACTS:
        problems.append("impact must be one of %s" % ", ".join(IMPACTS))
    out["impact"] = doc.get("impact")
    if doc.get("confirmation") not in CONFIRMATION:
        problems.append("confirmation must be one of %s" % ", ".join(CONFIRMATION))
    out["confirmation"] = doc.get("confirmation")

    aff = doc.get("affected")
    if not isinstance(aff, dict) or set(aff) - {"symbols", "sector", "mapping_confidence"}:
        problems.append("affected must be {symbols, sector, mapping_confidence}")
    else:
        syms = aff.get("symbols")
        if (not isinstance(syms, list) or len(syms) > 10
                or any(not isinstance(x, str) or not x.replace("&", "").replace("-", "").isalnum() or len(x) > 20 for x in syms)):
            problems.append("affected.symbols must be a short list of NSE symbols")
        if aff.get("mapping_confidence") not in CONFIDENCE:
            problems.append("affected.mapping_confidence must be low, medium or high")
        sector = aff.get("sector")
        if sector is not None and (not isinstance(sector, str) or len(sector) > 80):
            problems.append("affected.sector must be a short string or null")
        out["affected"] = {"symbols": [s.upper() for s in syms] if isinstance(syms, list) else [],
                           "sector": clean_text(sector, 80) if isinstance(sector, str) else None,
                           "mapping_confidence": aff.get("mapping_confidence")}

    th = doc.get("time_horizon")
    if not isinstance(th, dict) or set(th) - {"value", "why"} or th.get("value") not in HORIZONS \
            or not isinstance(th.get("why"), str) or not th["why"].strip() or len(th["why"]) > MAX_LEN:
        problems.append("time_horizon must be {value: one of %s, why: text}" % ", ".join(HORIZONS))
    else:
        out["time_horizon"] = {"value": th["value"], "why": clean_text(th["why"], MAX_LEN)}

    srcs = doc.get("sources")
    if not isinstance(srcs, list) or not srcs or len(srcs) > 10:
        problems.append("sources must be a non-empty list of {url, published_at} taken from the input")
    else:
        cleaned = []
        for s in srcs:
            if not isinstance(s, dict) or set(s) - {"url", "published_at"}:
                problems.append("each source is {url, published_at}")
                break
            url = safe_url(s.get("url"))
            if not url or url not in allowed_sources:
                problems.append("source %r was not in the provided input (a citation cannot be invented)" % str(s.get("url"))[:80])
                break
            cleaned.append({"url": url, "published_at": allowed_sources[url]})   # the stored time, not the AI's
        out["sources"] = cleaned
    if problems:
        raise SchemaError("; ".join(problems))
    return out
