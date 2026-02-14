from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class TimeRange(BaseModel):
    from_ts: datetime = Field(alias="from")
    to_ts: datetime = Field(alias="to")
    timezone: str


class Kpis(BaseModel):
    focus_minutes: float
    distracting_minutes: float
    neutral_minutes: float
    afk_minutes: float
    unknown_minutes: float
    total_active_minutes: float
    deep_work_sessions: int
    avg_time_to_distraction_minutes: float
    context_switches_per_hour: float


class BreakdownItem(BaseModel):
    label: str
    minutes: float
    share: float


class TopAppItem(BaseModel):
    app: str
    minutes: float


class SummaryResponse(BaseModel):
    range: TimeRange
    kpis: Kpis
    category_breakdown: list[BreakdownItem]
    top_apps: list[TopAppItem]


class TimelinePoint(BaseModel):
    ts: datetime
    category: str
    focus_label: str
    app: str | None = None
    workspace: str | None = None
    source: str


class TimelineResponse(BaseModel):
    range: TimeRange
    step_seconds: int
    points: list[TimelinePoint]


class FocusSession(BaseModel):
    start_ts: datetime
    end_ts: datetime
    duration_minutes: float
    end_reason: str
    switches: int
    start_workspace: str | None = None
    end_workspace: str | None = None
    start_app: str | None = None
    end_app: str | None = None


class FocusSessionsResponse(BaseModel):
    range: TimeRange
    sessions: list[FocusSession]


class FlowEdge(BaseModel):
    from_label: str = Field(alias="from")
    to_label: str = Field(alias="to")
    count: int


class FlowSequence(BaseModel):
    sequence: str
    count: int


class FlowsResponse(BaseModel):
    range: TimeRange
    transitions: list[FlowEdge]
    sequences: list[FlowSequence]


class ClassificationRow(BaseModel):
    fingerprint_hash: str
    domain: str
    title_norm: str
    path_pattern: str
    example_url: str
    sample_count: int
    observed_minutes: float
    category: str
    focus_label: str
    source: str
    confidence: float
    reason_short: str


class ClassificationsResponse(BaseModel):
    rows: list[ClassificationRow]
    total: int


class OverrideRequest(BaseModel):
    fingerprint_hash: str
    category: str
    focus_label: str
    note: str = ""


class ClassifyPendingRequest(BaseModel):
    limit: int = 25


class ClassifiedItem(BaseModel):
    fingerprint_hash: str
    category: str
    focus_label: str
    confidence: float
    reason_short: str
    source: str


class ClassifyPendingResponse(BaseModel):
    processed: int
    created: int
    rows: list[ClassifiedItem]


class MetaResponse(BaseModel):
    timezone: str
    categories: list[str]
    focus_labels: list[str]
    refresh_interval_seconds: int
    llm_enabled: bool
    default_distraction_seconds: int
