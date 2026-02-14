from __future__ import annotations

import hmac
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from .analytics_engine import AnalyticsEngine
from .config import Settings, get_settings
from .schemas import (
    ClassificationsResponse,
    ClassifyPendingRequest,
    ClassifyPendingResponse,
    ClassificationRow,
    FlowsResponse,
    FocusSessionsResponse,
    MetaResponse,
    OverrideRequest,
    SummaryResponse,
    TimelineResponse,
)


@lru_cache(maxsize=1)
def _cached_settings() -> Settings:
    return get_settings()


@lru_cache(maxsize=1)
def _cached_engine() -> AnalyticsEngine:
    return AnalyticsEngine(_cached_settings())


def _parse_dt(value: str, local_tz: ZoneInfo) -> datetime:
    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=local_tz)
    return dt.astimezone(UTC).replace(tzinfo=None)


def _resolve_range(
    from_raw: str | None, to_raw: str | None, timezone_name: str
) -> tuple[datetime, datetime]:
    local_tz = ZoneInfo(timezone_name)
    now_utc = datetime.now(UTC).replace(tzinfo=None)
    if to_raw:
        to_utc = _parse_dt(to_raw, local_tz)
    else:
        to_utc = now_utc
    if from_raw:
        from_utc = _parse_dt(from_raw, local_tz)
    else:
        from_utc = to_utc - timedelta(hours=24)
    if from_utc >= to_utc:
        raise ValueError("'from' must be before 'to'")
    return from_utc, to_utc


app = FastAPI(title="ActiveWatcher Insights API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cached_settings().cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _require_api_key(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
) -> None:
    configured_api_key = _cached_settings().api_key
    if configured_api_key is None:
        return
    if x_api_key is None or not hmac.compare_digest(x_api_key, configured_api_key):
        raise HTTPException(status_code=401, detail="Invalid API key")


@app.on_event("startup")
def startup() -> None:
    _cached_engine().ensure_fresh(force=True)


@app.get("/api/health")
def health() -> dict:
    settings = _cached_settings()
    return {
        "ok": True,
        "source_db": str(settings.source_db_path),
        "analytics_db": str(settings.analytics_db_path),
        "timezone": settings.timezone_name,
    }


@app.get("/api/meta", response_model=MetaResponse)
def meta() -> dict:
    return _cached_engine().metadata()


@app.post("/api/admin/refresh")
def refresh(_: None = Depends(_require_api_key)) -> dict:
    _cached_engine().ensure_fresh(force=True)
    return {"ok": True}


@app.get("/api/summary", response_model=SummaryResponse)
def summary(
    from_raw: str | None = Query(None, alias="from"),
    to_raw: str | None = Query(None, alias="to"),
    step_seconds: int = Query(60, ge=30, le=900),
) -> dict:
    settings = _cached_settings()
    try:
        from_utc, to_utc = _resolve_range(from_raw, to_raw, settings.timezone_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return _cached_engine().get_summary(from_utc, to_utc, step_seconds)


@app.get("/api/timeline", response_model=TimelineResponse)
def timeline(
    from_raw: str | None = Query(None, alias="from"),
    to_raw: str | None = Query(None, alias="to"),
    step_seconds: int = Query(60, ge=30, le=900),
) -> dict:
    settings = _cached_settings()
    try:
        from_utc, to_utc = _resolve_range(from_raw, to_raw, settings.timezone_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _cached_engine().get_timeline(from_utc, to_utc, step_seconds)


@app.get("/api/focus/sessions", response_model=FocusSessionsResponse)
def focus_sessions(
    from_raw: str | None = Query(None, alias="from"),
    to_raw: str | None = Query(None, alias="to"),
    step_seconds: int = Query(60, ge=30, le=900),
) -> dict:
    settings = _cached_settings()
    try:
        from_utc, to_utc = _resolve_range(from_raw, to_raw, settings.timezone_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _cached_engine().get_focus_sessions(from_utc, to_utc, step_seconds)


@app.get("/api/flows/apps", response_model=FlowsResponse)
def app_flows(
    from_raw: str | None = Query(None, alias="from"),
    to_raw: str | None = Query(None, alias="to"),
    limit: int = Query(25, ge=5, le=200),
) -> dict:
    settings = _cached_settings()
    try:
        from_utc, to_utc = _resolve_range(from_raw, to_raw, settings.timezone_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _cached_engine().get_app_flows(from_utc, to_utc, limit=limit)


@app.get("/api/flows/workspaces", response_model=FlowsResponse)
def workspace_flows(
    from_raw: str | None = Query(None, alias="from"),
    to_raw: str | None = Query(None, alias="to"),
    limit: int = Query(25, ge=5, le=200),
) -> dict:
    settings = _cached_settings()
    try:
        from_utc, to_utc = _resolve_range(from_raw, to_raw, settings.timezone_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _cached_engine().get_workspace_flows(from_utc, to_utc, limit=limit)


@app.get("/api/tabs/classifications", response_model=ClassificationsResponse)
def tab_classifications(
    status: str = Query("all", pattern="^(all|unknown|manual|rule|llm)$"),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
) -> dict:
    return _cached_engine().list_classifications(
        status=status, limit=limit, offset=offset
    )


@app.post("/api/tabs/classifications/override", response_model=ClassificationRow)
def override_classification(
    payload: OverrideRequest,
    _: None = Depends(_require_api_key),
) -> dict:
    try:
        return _cached_engine().set_classification_override(
            fingerprint_hash_value=payload.fingerprint_hash,
            category=payload.category,
            focus_label=payload.focus_label,
            note=payload.note,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/llm/classify-pending", response_model=ClassifyPendingResponse)
def classify_pending(
    payload: ClassifyPendingRequest,
    _: None = Depends(_require_api_key),
) -> dict:
    return _cached_engine().classify_pending_tabs(limit=payload.limit)
