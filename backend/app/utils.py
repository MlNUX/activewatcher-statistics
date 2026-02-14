from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime
from urllib.parse import urlparse


_DIGIT_RE = re.compile(r"\d+")
_MULTISPACE_RE = re.compile(r"\s+")


def parse_utc_timestamp(ts: str | None) -> datetime | None:
    if ts is None:
        return None
    normalized = ts.strip()
    if not normalized:
        return None
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).replace(tzinfo=None)


def iso_utc(ts: datetime) -> str:
    return ts.replace(tzinfo=UTC).isoformat().replace("+00:00", "Z")


def normalize_text(value: str | None) -> str:
    if not value:
        return ""
    lowered = value.strip().lower()
    lowered = _MULTISPACE_RE.sub(" ", lowered)
    return lowered


def extract_domain(url: str) -> str:
    if not url:
        return ""
    parsed = urlparse(url)
    scheme = (parsed.scheme or "").lower()

    if scheme in {"http", "https"}:
        return (parsed.netloc or "").lower()
    if scheme == "file":
        return "file://"
    if scheme == "chrome":
        head = parsed.netloc or parsed.path.split("/")[0]
        head = head.lower()
        return f"chrome://{head}" if head else "chrome://"
    if scheme == "about":
        return "about"
    if scheme:
        return f"{scheme}://{(parsed.netloc or '').lower()}".rstrip("://")

    return (parsed.netloc or parsed.path or "").lower()


def normalized_path_pattern(url: str) -> str:
    if not url:
        return ""
    parsed = urlparse(url)
    scheme = (parsed.scheme or "").lower()

    if scheme == "file":
        path = parsed.path.lower()
        extension = path.rsplit(".", 1)[-1] if "." in path else ""
        return f"file:{extension}" if extension else "file"

    path = (parsed.path or "").lower()
    path = _DIGIT_RE.sub(":n", path)
    if len(path) > 120:
        path = path[:120]
    return path


def fingerprint_hash(domain: str, title_norm: str, path_pattern: str) -> str:
    payload = f"{domain}|{title_norm}|{path_pattern}".encode("utf-8")
    return hashlib.sha1(payload).hexdigest()


def overlap_seconds(
    start_a: datetime, end_a: datetime, start_b: datetime, end_b: datetime
) -> float:
    lo = max(start_a, start_b)
    hi = min(end_a, end_b)
    if hi <= lo:
        return 0.0
    return (hi - lo).total_seconds()
