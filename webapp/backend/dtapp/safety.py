"""Untrusted text: strip markup and control characters, allow only http(s) links."""
import html
import re
import urllib.parse

TAG = re.compile(r"<[^>]*>")
CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
SPACES = re.compile(r"[ \t\r\n]+")


def clean_text(value, limit=600):
    """Plain text only. The UI also escapes it (React), this is defence in depth and keeps the DB clean."""
    if value is None:
        return ""
    text = html.unescape(str(value))
    text = TAG.sub(" ", text)
    text = CTRL.sub("", text)
    text = SPACES.sub(" ", text).strip()
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def safe_url(value):
    """Return the URL if it is a plain http(s) link, else ''. Blocks javascript:, data:, file: and the like."""
    if not value:
        return ""
    u = str(value).strip()
    try:
        p = urllib.parse.urlparse(u)
    except ValueError:
        return ""
    if p.scheme not in ("http", "https") or not p.netloc or any(ch in u for ch in " \t\r\n<>\"'"):
        return ""
    return u[:2000]
