from __future__ import annotations

import json
import sqlite3
import threading
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from math import ceil
from zoneinfo import ZoneInfo

import duckdb
import httpx

from .config import Settings
from .rules import RulesEngine
from .utils import (
    extract_domain,
    fingerprint_hash,
    iso_utc,
    normalize_text,
    normalized_path_pattern,
    parse_utc_timestamp,
)


@dataclass(slots=True)
class Segment:
    start: datetime
    end: datetime
    category: str
    focus_label: str
    app: str | None
    workspace: str | None
    source: str


@dataclass(slots=True)
class WorkspaceSegment:
    start: datetime
    end: datetime
    workspace: str | None


@dataclass(slots=True)
class LLMResult:
    category: str
    focus_label: str
    confidence: float
    reason_short: str


def _as_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    if isinstance(value, (int, float)):
        return value != 0
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _safe_str(value: object) -> str:
    if value is None:
        return ""
    return str(value)


def _safe_int(value: object) -> int | None:
    if value is None:
        return None
    try:
        return int(str(value))
    except (ValueError, TypeError):
        return None


def _duration_seconds(start: datetime, end: datetime) -> float:
    return max(0.0, (end - start).total_seconds())


class AnalyticsEngine:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.rules = RulesEngine(settings.rules_path)
        self._db_lock = threading.RLock()
        self._last_refresh_utc: datetime | None = None
        self._timezone = ZoneInfo(settings.timezone_name)

        settings.analytics_db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = duckdb.connect(str(settings.analytics_db_path))
        self._conn.execute("PRAGMA threads=4")
        self._init_schema()

    def _init_schema(self) -> None:
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS tab_classification_llm (
              fingerprint_hash VARCHAR PRIMARY KEY,
              category VARCHAR NOT NULL,
              focus_label VARCHAR NOT NULL,
              confidence DOUBLE NOT NULL,
              reason_short VARCHAR NOT NULL,
              updated_at TIMESTAMP NOT NULL
            )
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS tab_classification_override (
              fingerprint_hash VARCHAR PRIMARY KEY,
              category VARCHAR NOT NULL,
              focus_label VARCHAR NOT NULL,
              note VARCHAR NOT NULL,
              updated_at TIMESTAMP NOT NULL
            )
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS tab_classification_effective (
              fingerprint_hash VARCHAR PRIMARY KEY,
              category VARCHAR NOT NULL,
              focus_label VARCHAR NOT NULL,
              confidence DOUBLE NOT NULL,
              source VARCHAR NOT NULL,
              reason_short VARCHAR NOT NULL,
              updated_at TIMESTAMP NOT NULL
            )
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS meta (
              key VARCHAR PRIMARY KEY,
              value VARCHAR NOT NULL
            )
            """
        )

    def ensure_fresh(self, force: bool = False) -> None:
        with self._db_lock:
            now = datetime.now(UTC).replace(tzinfo=None)
            if not force and self._last_refresh_utc is not None:
                age_s = (now - self._last_refresh_utc).total_seconds()
                if age_s < self.settings.refresh_interval_seconds:
                    return
            self._refresh_materialized_tables()
            self._last_refresh_utc = datetime.now(UTC).replace(tzinfo=None)

    def _read_source_events(self) -> list[tuple]:
        if not self.settings.source_db_path.exists():
            raise FileNotFoundError(
                f"source DB not found: {self.settings.source_db_path}"
            )

        source_uri = f"file:{self.settings.source_db_path}?mode=ro"
        conn = sqlite3.connect(source_uri, uri=True)
        try:
            cursor = conn.execute(
                """
                SELECT id, bucket, source, start_ts, end_ts, last_seen_ts, data_json
                FROM events
                ORDER BY id
                """
            )
            return cursor.fetchall()
        finally:
            conn.close()

    def _replace_table(
        self, table_name: str, columns_sql: str, rows: list[tuple]
    ) -> None:
        self._conn.execute(f"DROP TABLE IF EXISTS {table_name}")
        self._conn.execute(f"CREATE TABLE {table_name} ({columns_sql})")
        if rows:
            placeholders = ", ".join(["?"] * len(rows[0]))
            self._conn.executemany(
                f"INSERT INTO {table_name} VALUES ({placeholders})", rows
            )

    def _refresh_materialized_tables(self) -> None:
        events = self._read_source_events()

        window_rows: list[tuple] = []
        workspace_rows: list[tuple] = []
        workspace_switch_rows: list[tuple] = []
        idle_rows: list[tuple] = []
        tab_rows: list[tuple] = []
        fingerprint_map: dict[str, dict[str, object]] = {}

        for (
            event_id,
            bucket,
            source,
            start_raw,
            end_raw,
            last_seen_raw,
            data_json,
        ) in events:
            start_ts = parse_utc_timestamp(start_raw)
            end_ts = parse_utc_timestamp(end_raw) or parse_utc_timestamp(last_seen_raw)
            if start_ts is None:
                continue
            if end_ts is None:
                end_ts = start_ts
            if end_ts < start_ts:
                end_ts = start_ts
            duration_s = _duration_seconds(start_ts, end_ts)

            try:
                data = json.loads(data_json) if data_json else {}
            except json.JSONDecodeError:
                data = {}

            if bucket == "window":
                app = _safe_str(data.get("app") or "__unknown__")
                title = _safe_str(data.get("title"))
                workspace = _safe_str(data.get("workspace"))
                no_focus = _as_bool(data.get("no_focus"))
                window_rows.append(
                    (
                        int(event_id),
                        start_ts,
                        end_ts,
                        duration_s,
                        app,
                        title,
                        workspace,
                        no_focus,
                        _safe_str(source),
                    )
                )

            elif bucket == "workspace":
                focused_workspace = _safe_str(
                    data.get("focused_workspace") or data.get("workspace")
                )
                focused_app = _safe_str(data.get("focused_app") or data.get("app"))
                focused_title = _safe_str(
                    data.get("focused_title") or data.get("title")
                )
                if "focused_no_focus" in data:
                    focused_no_focus = _as_bool(data.get("focused_no_focus"))
                else:
                    focused_no_focus = _as_bool(data.get("no_focus"))
                monitor = _safe_str(data.get("focused_monitor") or data.get("monitor"))
                workspace_rows.append(
                    (
                        int(event_id),
                        start_ts,
                        end_ts,
                        duration_s,
                        focused_workspace,
                        focused_app,
                        focused_title,
                        focused_no_focus,
                        monitor,
                    )
                )

            elif bucket == "workspace_switch":
                from_workspace = _safe_str(data.get("from_workspace"))
                to_workspace = _safe_str(data.get("to_workspace"))
                focused_app = _safe_str(data.get("focused_app"))
                focused_title = _safe_str(data.get("focused_title"))
                workspace_switch_rows.append(
                    (
                        int(event_id),
                        start_ts,
                        from_workspace,
                        to_workspace,
                        focused_app,
                        focused_title,
                    )
                )

            elif bucket == "idle":
                afk = _as_bool(data.get("afk"))
                threshold_seconds = _safe_int(data.get("threshold_seconds")) or 0
                idle_rows.append(
                    (
                        int(event_id),
                        start_ts,
                        end_ts,
                        duration_s,
                        afk,
                        threshold_seconds,
                    )
                )

            elif bucket == "browser_tabs":
                tabs = data.get("tabs")
                if not isinstance(tabs, list):
                    continue

                for tab in tabs:
                    if not isinstance(tab, dict):
                        continue
                    url = _safe_str(tab.get("url") or tab.get("pending_url"))
                    title = _safe_str(tab.get("title"))
                    domain = extract_domain(url)
                    title_norm = normalize_text(title)
                    path_pattern = normalized_path_pattern(url)
                    fp = fingerprint_hash(domain, title_norm, path_pattern)

                    active = _as_bool(tab.get("active"))
                    pinned = _as_bool(tab.get("pinned"))
                    incognito = _as_bool(tab.get("incognito"))
                    audible = _as_bool(tab.get("audible"))
                    muted = _as_bool(tab.get("muted"))
                    window_id = _safe_int(tab.get("window_id"))

                    tab_rows.append(
                        (
                            int(event_id),
                            start_ts,
                            end_ts,
                            duration_s,
                            fp,
                            url,
                            domain,
                            title,
                            active,
                            pinned,
                            incognito,
                            audible,
                            muted,
                            window_id,
                        )
                    )

                    if fp not in fingerprint_map:
                        fingerprint_map[fp] = {
                            "domain": domain,
                            "title_norm": title_norm,
                            "path_pattern": path_pattern,
                            "example_url": url,
                            "last_seen_ts": end_ts,
                            "sample_count": 0,
                        }

                    entry = fingerprint_map[fp]
                    current_count = _safe_int(entry.get("sample_count")) or 0
                    entry["sample_count"] = current_count + 1
                    last_seen = entry.get("last_seen_ts")
                    if isinstance(last_seen, datetime) and end_ts > last_seen:
                        entry["last_seen_ts"] = end_ts
                    if not entry["example_url"] and url:
                        entry["example_url"] = url

        fingerprint_rows = [
            (
                fp,
                data["domain"],
                data["title_norm"],
                data["path_pattern"],
                data["example_url"],
                data["last_seen_ts"],
                _safe_int(data.get("sample_count")) or 0,
            )
            for fp, data in fingerprint_map.items()
        ]

        self._replace_table(
            "fact_window_intervals",
            """
            event_id BIGINT,
            start_ts TIMESTAMP,
            end_ts TIMESTAMP,
            duration_s DOUBLE,
            app VARCHAR,
            title VARCHAR,
            workspace VARCHAR,
            no_focus BOOLEAN,
            source VARCHAR
            """,
            window_rows,
        )
        self._replace_table(
            "fact_workspace_intervals",
            """
            event_id BIGINT,
            start_ts TIMESTAMP,
            end_ts TIMESTAMP,
            duration_s DOUBLE,
            workspace VARCHAR,
            focused_app VARCHAR,
            focused_title VARCHAR,
            focused_no_focus BOOLEAN,
            monitor VARCHAR
            """,
            workspace_rows,
        )
        self._replace_table(
            "fact_workspace_switches",
            """
            event_id BIGINT,
            start_ts TIMESTAMP,
            from_workspace VARCHAR,
            to_workspace VARCHAR,
            focused_app VARCHAR,
            focused_title VARCHAR
            """,
            workspace_switch_rows,
        )
        self._replace_table(
            "fact_idle_intervals",
            """
            event_id BIGINT,
            start_ts TIMESTAMP,
            end_ts TIMESTAMP,
            duration_s DOUBLE,
            afk BOOLEAN,
            threshold_seconds INTEGER
            """,
            idle_rows,
        )
        self._replace_table(
            "fact_tab_observations",
            """
            event_id BIGINT,
            start_ts TIMESTAMP,
            end_ts TIMESTAMP,
            duration_s DOUBLE,
            fingerprint_hash VARCHAR,
            url VARCHAR,
            domain VARCHAR,
            title VARCHAR,
            active BOOLEAN,
            pinned BOOLEAN,
            incognito BOOLEAN,
            audible BOOLEAN,
            muted BOOLEAN,
            window_id BIGINT
            """,
            tab_rows,
        )
        self._replace_table(
            "tab_fingerprint",
            """
            fingerprint_hash VARCHAR,
            domain VARCHAR,
            title_norm VARCHAR,
            path_pattern VARCHAR,
            example_url VARCHAR,
            last_seen_ts TIMESTAMP,
            sample_count BIGINT
            """,
            fingerprint_rows,
        )

        self._refresh_effective_classifications()
        self._conn.execute(
            """
            INSERT INTO meta(key, value)
            VALUES ('last_materialized_refresh_utc', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            [iso_utc(datetime.now(UTC).replace(tzinfo=None))],
        )

    def _valid_category(self, value: str) -> bool:
        return value in self.rules.categories

    def _valid_focus_label(self, value: str) -> bool:
        return value in self.rules.focus_labels

    def _refresh_effective_classifications(self) -> None:
        llm_rows = self._conn.execute(
            """
            SELECT fingerprint_hash, category, focus_label, confidence, reason_short
            FROM tab_classification_llm
            """
        ).fetchall()
        override_rows = self._conn.execute(
            """
            SELECT fingerprint_hash, category, focus_label, note
            FROM tab_classification_override
            """
        ).fetchall()
        fingerprints = self._conn.execute(
            """
            SELECT fingerprint_hash, domain, title_norm, path_pattern, example_url
            FROM tab_fingerprint
            """
        ).fetchall()

        llm_map = {
            row[0]: {
                "category": row[1],
                "focus_label": row[2],
                "confidence": float(row[3]),
                "reason_short": row[4],
            }
            for row in llm_rows
        }
        override_map = {
            row[0]: {
                "category": row[1],
                "focus_label": row[2],
                "note": row[3],
            }
            for row in override_rows
        }

        now = datetime.now(UTC).replace(tzinfo=None)
        effective_rows: list[tuple] = []
        for fp, domain, title_norm, path_pattern, example_url in fingerprints:
            if fp in override_map:
                override = override_map[fp]
                category = override["category"]
                focus_label = override["focus_label"]
                if not self._valid_category(category):
                    category = "unknown"
                if not self._valid_focus_label(focus_label):
                    focus_label = "unknown"
                effective_rows.append(
                    (
                        fp,
                        category,
                        focus_label,
                        1.0,
                        "manual",
                        normalize_text(override.get("note") or "manual override")[:160],
                        now,
                    )
                )
                continue

            rule_match = self.rules.classify_tab(
                domain=domain or "",
                url=example_url or "",
                title=title_norm or "",
                path_pattern=path_pattern or "",
            )
            if rule_match is not None:
                effective_rows.append(
                    (
                        fp,
                        rule_match.category,
                        rule_match.focus_label,
                        rule_match.confidence,
                        "rule",
                        rule_match.reason_short,
                        now,
                    )
                )
                continue

            llm_match = llm_map.get(fp)
            if (
                llm_match is not None
                and self._valid_category(llm_match["category"])
                and self._valid_focus_label(llm_match["focus_label"])
            ):
                effective_rows.append(
                    (
                        fp,
                        llm_match["category"],
                        llm_match["focus_label"],
                        float(llm_match["confidence"]),
                        "llm",
                        llm_match["reason_short"],
                        now,
                    )
                )
                continue

            effective_rows.append(
                (fp, "unknown", "unknown", 0.0, "unknown", "not classified", now)
            )

        self._replace_table(
            "tab_classification_effective",
            """
            fingerprint_hash VARCHAR,
            category VARCHAR,
            focus_label VARCHAR,
            confidence DOUBLE,
            source VARCHAR,
            reason_short VARCHAR,
            updated_at TIMESTAMP
            """,
            effective_rows,
        )

    def _segment_at(
        self, segments: list[Segment], idx: int, ts: datetime
    ) -> tuple[Segment | None, int]:
        while idx < len(segments) and segments[idx].end <= ts:
            idx += 1
        if idx < len(segments):
            seg = segments[idx]
            if seg.start <= ts < seg.end:
                return seg, idx
        return None, idx

    def _workspace_at(
        self, segments: list[WorkspaceSegment], idx: int, ts: datetime
    ) -> tuple[str | None, int]:
        while idx < len(segments) and segments[idx].end <= ts:
            idx += 1
        if idx < len(segments):
            seg = segments[idx]
            if seg.start <= ts < seg.end:
                return seg.workspace, idx
        return None, idx

    def _timeline_points_utc(
        self, start_utc: datetime, end_utc: datetime, step_seconds: int
    ) -> list[dict]:
        window_rows = self._conn.execute(
            """
            SELECT start_ts, end_ts, app, title, workspace
            FROM fact_window_intervals
            WHERE end_ts > ? AND start_ts < ?
            ORDER BY start_ts
            """,
            [start_utc, end_utc],
        ).fetchall()
        tab_rows = self._conn.execute(
            """
            SELECT t.start_ts, t.end_ts, t.domain, t.title,
                   COALESCE(c.category, 'unknown') AS category,
                   COALESCE(c.focus_label, 'unknown') AS focus_label
            FROM fact_tab_observations t
            LEFT JOIN tab_classification_effective c USING (fingerprint_hash)
            WHERE t.active = TRUE
              AND t.end_ts > ?
              AND t.start_ts < ?
            ORDER BY t.start_ts
            """,
            [start_utc, end_utc],
        ).fetchall()
        workspace_rows = self._conn.execute(
            """
            SELECT start_ts, end_ts, workspace
            FROM fact_workspace_intervals
            WHERE end_ts > ? AND start_ts < ?
            ORDER BY start_ts
            """,
            [start_utc, end_utc],
        ).fetchall()
        afk_rows = self._conn.execute(
            """
            SELECT start_ts, end_ts
            FROM fact_idle_intervals
            WHERE afk = TRUE AND end_ts > ? AND start_ts < ?
            ORDER BY start_ts
            """,
            [start_utc, end_utc],
        ).fetchall()

        app_segments: list[Segment] = []
        for start_ts, end_ts, app, title, workspace in window_rows:
            app_name = app or "__unknown__"
            if self.rules.is_browser_app(app_name):
                continue
            classification = self.rules.classify_app(app_name, title or "")
            app_segments.append(
                Segment(
                    start=start_ts,
                    end=end_ts,
                    category=classification.category,
                    focus_label=classification.focus_label,
                    app=app_name,
                    workspace=workspace,
                    source="window",
                )
            )

        tab_segments = [
            Segment(
                start=row[0],
                end=row[1],
                category=row[4],
                focus_label=row[5],
                app=f"browser:{row[2] or 'unknown'}",
                workspace=None,
                source="tabs",
            )
            for row in tab_rows
        ]
        afk_segments = [
            Segment(
                start=row[0],
                end=row[1],
                category="afk",
                focus_label="afk",
                app="afk",
                workspace=None,
                source="idle",
            )
            for row in afk_rows
        ]
        workspace_segments = [
            WorkspaceSegment(start=row[0], end=row[1], workspace=row[2])
            for row in workspace_rows
        ]

        app_segments.sort(key=lambda s: s.start)
        tab_segments.sort(key=lambda s: s.start)
        afk_segments.sort(key=lambda s: s.start)
        workspace_segments.sort(key=lambda s: s.start)

        points: list[dict] = []
        app_idx = 0
        tab_idx = 0
        afk_idx = 0
        workspace_idx = 0
        step = timedelta(seconds=step_seconds)

        cursor = start_utc
        while cursor < end_utc:
            mid = cursor + step / 2
            if mid > end_utc:
                mid = end_utc

            afk_seg, afk_idx = self._segment_at(afk_segments, afk_idx, mid)
            tab_seg, tab_idx = self._segment_at(tab_segments, tab_idx, mid)
            app_seg, app_idx = self._segment_at(app_segments, app_idx, mid)
            workspace, workspace_idx = self._workspace_at(
                workspace_segments, workspace_idx, mid
            )

            chosen = None
            if afk_seg is not None:
                chosen = afk_seg
            elif tab_seg is not None:
                chosen = tab_seg
            elif app_seg is not None:
                chosen = app_seg

            if chosen is None:
                points.append(
                    {
                        "ts": cursor,
                        "category": "unknown",
                        "focus_label": "unknown",
                        "app": None,
                        "workspace": workspace,
                        "source": "none",
                    }
                )
            else:
                points.append(
                    {
                        "ts": cursor,
                        "category": chosen.category,
                        "focus_label": chosen.focus_label,
                        "app": chosen.app,
                        "workspace": chosen.workspace or workspace,
                        "source": chosen.source,
                    }
                )

            cursor = min(cursor + step, end_utc)

        return points

    def _to_local(self, ts_utc_naive: datetime) -> datetime:
        return ts_utc_naive.replace(tzinfo=UTC).astimezone(self._timezone)

    def _time_range_payload(self, start_utc: datetime, end_utc: datetime) -> dict:
        return {
            "from": self._to_local(start_utc),
            "to": self._to_local(end_utc),
            "timezone": self.settings.timezone_name,
        }

    def get_timeline(
        self, start_utc: datetime, end_utc: datetime, step_seconds: int
    ) -> dict:
        with self._db_lock:
            self.ensure_fresh()
            points_utc = self._timeline_points_utc(start_utc, end_utc, step_seconds)
            points = [
                {
                    **point,
                    "ts": self._to_local(point["ts"]),
                }
                for point in points_utc
            ]
            return {
                "range": self._time_range_payload(start_utc, end_utc),
                "step_seconds": step_seconds,
                "points": points,
            }

    def get_focus_sessions(
        self, start_utc: datetime, end_utc: datetime, step_seconds: int
    ) -> dict:
        with self._db_lock:
            self.ensure_fresh()
            points = self._timeline_points_utc(start_utc, end_utc, step_seconds)
            if not points:
                return {
                    "range": self._time_range_payload(start_utc, end_utc),
                    "sessions": [],
                }

            distraction_seconds = int(
                self.rules.focus_session.get("distraction_seconds", 90)
            )
            required_distraction_bins = max(1, ceil(distraction_seconds / step_seconds))

            sessions: list[dict] = []
            i = 0
            while i < len(points):
                point = points[i]
                if point["focus_label"] != "focused":
                    i += 1
                    continue

                start_idx = i
                switches = 0
                j = i + 1
                while j < len(points) and points[j]["focus_label"] == "focused":
                    if points[j].get("app") != points[j - 1].get("app") or points[
                        j
                    ].get("workspace") != points[j - 1].get("workspace"):
                        switches += 1
                    j += 1

                if j < len(points):
                    end_ts = points[j]["ts"]
                    end_focus = points[j]["focus_label"]
                    if end_focus == "afk":
                        end_reason = "afk"
                    elif end_focus == "distracting":
                        distraction_bins = 1
                        k = j + 1
                        while (
                            k < len(points)
                            and points[k]["focus_label"] == "distracting"
                        ):
                            distraction_bins += 1
                            k += 1
                        end_reason = (
                            "distracting"
                            if distraction_bins >= required_distraction_bins
                            else "context_switch"
                        )
                    elif end_focus == "unknown":
                        end_reason = "unknown"
                    else:
                        end_reason = "context_switch"
                else:
                    end_ts = end_utc
                    end_reason = "range_end"

                start_ts = points[start_idx]["ts"]
                duration_minutes = max(0.0, (end_ts - start_ts).total_seconds() / 60.0)
                if duration_minutes > 0.0:
                    sessions.append(
                        {
                            "start_ts": self._to_local(start_ts),
                            "end_ts": self._to_local(end_ts),
                            "duration_minutes": round(duration_minutes, 2),
                            "end_reason": end_reason,
                            "switches": switches,
                            "start_workspace": points[start_idx].get("workspace"),
                            "end_workspace": points[min(j, len(points) - 1)].get(
                                "workspace"
                            ),
                            "start_app": points[start_idx].get("app"),
                            "end_app": points[min(j, len(points) - 1)].get("app"),
                        }
                    )

                i = max(j, i + 1)

            return {
                "range": self._time_range_payload(start_utc, end_utc),
                "sessions": sessions,
            }

    def get_summary(
        self, start_utc: datetime, end_utc: datetime, step_seconds: int
    ) -> dict:
        with self._db_lock:
            self.ensure_fresh()
            points = self._timeline_points_utc(start_utc, end_utc, step_seconds)
            focus_sessions = self.get_focus_sessions(start_utc, end_utc, step_seconds)[
                "sessions"
            ]

            minutes_per_bin = step_seconds / 60.0
            category_counter: Counter[str] = Counter()
            focus_counter: Counter[str] = Counter()
            switches = 0

            for idx, point in enumerate(points):
                category_counter[point["category"]] += 1
                focus_counter[point["focus_label"]] += 1
                if idx > 0:
                    prev = points[idx - 1]
                    if point.get("app") != prev.get("app") or point.get(
                        "workspace"
                    ) != prev.get("workspace"):
                        switches += 1

            category_minutes = {
                label: round(count * minutes_per_bin, 2)
                for label, count in category_counter.items()
            }
            focus_minutes = round(focus_counter.get("focused", 0) * minutes_per_bin, 2)
            distracting_minutes = round(
                focus_counter.get("distracting", 0) * minutes_per_bin, 2
            )
            neutral_minutes = round(
                (focus_counter.get("neutral", 0) + focus_counter.get("system", 0))
                * minutes_per_bin,
                2,
            )
            afk_minutes = round(focus_counter.get("afk", 0) * minutes_per_bin, 2)
            unknown_minutes = round(
                focus_counter.get("unknown", 0) * minutes_per_bin, 2
            )
            total_active_minutes = max(
                0.0, round((len(points) * minutes_per_bin) - afk_minutes, 2)
            )

            deep_work_sessions = len(
                [s for s in focus_sessions if s["duration_minutes"] >= 25.0]
            )
            distraction_sessions = [
                s for s in focus_sessions if s["end_reason"] == "distracting"
            ]
            avg_time_to_distraction = (
                round(
                    sum(s["duration_minutes"] for s in distraction_sessions)
                    / len(distraction_sessions),
                    2,
                )
                if distraction_sessions
                else 0.0
            )
            range_hours = max((end_utc - start_utc).total_seconds() / 3600.0, 0.001)
            context_switches_per_hour = round(switches / range_hours, 2)

            top_apps_rows = self._conn.execute(
                """
                SELECT app,
                       SUM(
                         GREATEST(
                           0,
                           DATE_DIFF('second', GREATEST(start_ts, ?), LEAST(end_ts, ?))
                         )
                       ) / 60.0 AS minutes
                FROM fact_window_intervals
                WHERE end_ts > ? AND start_ts < ?
                GROUP BY app
                ORDER BY minutes DESC
                LIMIT 12
                """,
                [start_utc, end_utc, start_utc, end_utc],
            ).fetchall()

            breakdown_total = sum(category_minutes.values()) or 1.0
            breakdown = [
                {
                    "label": label,
                    "minutes": minutes,
                    "share": round(minutes / breakdown_total, 4),
                }
                for label, minutes in sorted(
                    category_minutes.items(), key=lambda kv: kv[1], reverse=True
                )
            ]

            return {
                "range": self._time_range_payload(start_utc, end_utc),
                "kpis": {
                    "focus_minutes": focus_minutes,
                    "distracting_minutes": distracting_minutes,
                    "neutral_minutes": neutral_minutes,
                    "afk_minutes": afk_minutes,
                    "unknown_minutes": unknown_minutes,
                    "total_active_minutes": total_active_minutes,
                    "deep_work_sessions": deep_work_sessions,
                    "avg_time_to_distraction_minutes": avg_time_to_distraction,
                    "context_switches_per_hour": context_switches_per_hour,
                },
                "category_breakdown": breakdown,
                "top_apps": [
                    {"app": row[0], "minutes": round(float(row[1]), 2)}
                    for row in top_apps_rows
                ],
            }

    def _compress_sequence(self, values: list[str]) -> list[str]:
        if not values:
            return []
        compressed = [values[0]]
        for value in values[1:]:
            if value != compressed[-1]:
                compressed.append(value)
        return compressed

    def get_app_flows(
        self, start_utc: datetime, end_utc: datetime, limit: int = 25
    ) -> dict:
        with self._db_lock:
            self.ensure_fresh()
            rows = self._conn.execute(
                """
                SELECT app
                FROM fact_window_intervals
                WHERE end_ts > ? AND start_ts < ?
                ORDER BY start_ts
                """,
                [start_utc, end_utc],
            ).fetchall()
            apps = [row[0] or "__unknown__" for row in rows]
            compressed = self._compress_sequence(apps)

            edge_counter: Counter[tuple[str, str]] = Counter()
            seq_counter: Counter[tuple[str, str, str]] = Counter()
            for idx in range(len(compressed) - 1):
                edge_counter[(compressed[idx], compressed[idx + 1])] += 1
            for idx in range(len(compressed) - 2):
                seq_counter[
                    (compressed[idx], compressed[idx + 1], compressed[idx + 2])
                ] += 1

            transitions = [
                {"from": left, "to": right, "count": count}
                for (left, right), count in edge_counter.most_common(limit)
            ]
            sequences = [
                {"sequence": " -> ".join(seq), "count": count}
                for seq, count in seq_counter.most_common(limit)
            ]

            return {
                "range": self._time_range_payload(start_utc, end_utc),
                "transitions": transitions,
                "sequences": sequences,
            }

    def get_workspace_flows(
        self, start_utc: datetime, end_utc: datetime, limit: int = 25
    ) -> dict:
        with self._db_lock:
            self.ensure_fresh()
            rows = self._conn.execute(
                """
                SELECT from_workspace, to_workspace
                FROM fact_workspace_switches
                WHERE start_ts >= ? AND start_ts <= ?
                ORDER BY start_ts
                """,
                [start_utc, end_utc],
            ).fetchall()
            transitions_raw = [(row[0] or "?", row[1] or "?") for row in rows]
            sequence_values = [row[1] or "?" for row in rows]
            compressed = self._compress_sequence(sequence_values)

            edge_counter: Counter[tuple[str, str]] = Counter(transitions_raw)
            seq_counter: Counter[tuple[str, str, str]] = Counter()
            for idx in range(len(compressed) - 2):
                seq_counter[
                    (compressed[idx], compressed[idx + 1], compressed[idx + 2])
                ] += 1

            transitions = [
                {"from": left, "to": right, "count": count}
                for (left, right), count in edge_counter.most_common(limit)
            ]
            sequences = [
                {"sequence": " -> ".join(seq), "count": count}
                for seq, count in seq_counter.most_common(limit)
            ]

            return {
                "range": self._time_range_payload(start_utc, end_utc),
                "transitions": transitions,
                "sequences": sequences,
            }

    def list_classifications(self, status: str, limit: int, offset: int) -> dict:
        with self._db_lock:
            self.ensure_fresh()

            where_clause = ""
            params: list[object] = []
            if status == "unknown":
                where_clause = "WHERE c.category = 'unknown'"
            elif status in {"manual", "rule", "llm"}:
                where_clause = "WHERE c.source = ?"
                params.append(status)

            query = f"""
                WITH obs AS (
                  SELECT fingerprint_hash,
                         COUNT(*) AS sample_count,
                         SUM(duration_s) / 60.0 AS observed_minutes
                  FROM fact_tab_observations
                  GROUP BY fingerprint_hash
                )
                SELECT f.fingerprint_hash,
                       f.domain,
                       f.title_norm,
                       f.path_pattern,
                       f.example_url,
                       COALESCE(obs.sample_count, f.sample_count) AS sample_count,
                       COALESCE(obs.observed_minutes, 0.0) AS observed_minutes,
                       COALESCE(c.category, 'unknown') AS category,
                       COALESCE(c.focus_label, 'unknown') AS focus_label,
                       COALESCE(c.source, 'unknown') AS source,
                       COALESCE(c.confidence, 0.0) AS confidence,
                       COALESCE(c.reason_short, 'not classified') AS reason_short
                FROM tab_fingerprint f
                LEFT JOIN obs ON obs.fingerprint_hash = f.fingerprint_hash
                LEFT JOIN tab_classification_effective c ON c.fingerprint_hash = f.fingerprint_hash
                {where_clause}
                ORDER BY sample_count DESC, observed_minutes DESC
                LIMIT ? OFFSET ?
            """
            rows = self._conn.execute(query, [*params, limit, offset]).fetchall()

            total_query = f"""
                SELECT COUNT(*)
                FROM tab_fingerprint f
                LEFT JOIN tab_classification_effective c ON c.fingerprint_hash = f.fingerprint_hash
                {where_clause}
            """
            total_row = self._conn.execute(total_query, params).fetchone()
            if total_row is None:
                total = 0
            else:
                total = int(total_row[0])

            items = [
                {
                    "fingerprint_hash": row[0],
                    "domain": row[1],
                    "title_norm": row[2],
                    "path_pattern": row[3],
                    "example_url": row[4],
                    "sample_count": int(row[5]),
                    "observed_minutes": round(float(row[6]), 2),
                    "category": row[7],
                    "focus_label": row[8],
                    "source": row[9],
                    "confidence": round(float(row[10]), 3),
                    "reason_short": row[11],
                }
                for row in rows
            ]
            return {"rows": items, "total": total}

    def set_classification_override(
        self,
        fingerprint_hash_value: str,
        category: str,
        focus_label: str,
        note: str,
    ) -> dict:
        with self._db_lock:
            self.ensure_fresh()
            if not self._valid_category(category):
                raise ValueError(f"unknown category: {category}")
            if not self._valid_focus_label(focus_label):
                raise ValueError(f"unknown focus_label: {focus_label}")

            fingerprint_exists = self._conn.execute(
                """
                SELECT 1
                FROM tab_fingerprint
                WHERE fingerprint_hash = ?
                LIMIT 1
                """,
                [fingerprint_hash_value],
            ).fetchone()
            if fingerprint_exists is None:
                raise ValueError("fingerprint not found")

            now = datetime.now(UTC).replace(tzinfo=None)
            self._conn.execute(
                """
                INSERT INTO tab_classification_override (
                  fingerprint_hash, category, focus_label, note, updated_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(fingerprint_hash) DO UPDATE SET
                  category = excluded.category,
                  focus_label = excluded.focus_label,
                  note = excluded.note,
                  updated_at = excluded.updated_at
                """,
                [fingerprint_hash_value, category, focus_label, note[:200], now],
            )
            self._refresh_effective_classifications()

            row = self._conn.execute(
                """
                SELECT f.fingerprint_hash,
                       f.domain,
                       f.title_norm,
                       f.path_pattern,
                       f.example_url,
                       f.sample_count,
                       COALESCE(obs.observed_minutes, 0.0),
                       c.category,
                       c.focus_label,
                       c.source,
                       c.confidence,
                       c.reason_short
                FROM tab_fingerprint f
                LEFT JOIN (
                  SELECT fingerprint_hash, SUM(duration_s) / 60.0 AS observed_minutes
                  FROM fact_tab_observations
                  GROUP BY fingerprint_hash
                ) obs ON obs.fingerprint_hash = f.fingerprint_hash
                LEFT JOIN tab_classification_effective c ON c.fingerprint_hash = f.fingerprint_hash
                WHERE f.fingerprint_hash = ?
                """,
                [fingerprint_hash_value],
            ).fetchone()
            if row is None:
                raise ValueError("fingerprint not found")
            result_row = row

            return {
                "fingerprint_hash": result_row[0],
                "domain": result_row[1],
                "title_norm": result_row[2],
                "path_pattern": result_row[3],
                "example_url": result_row[4],
                "sample_count": int(result_row[5]),
                "observed_minutes": round(float(result_row[6]), 2),
                "category": result_row[7],
                "focus_label": result_row[8],
                "source": result_row[9],
                "confidence": round(float(result_row[10]), 3),
                "reason_short": result_row[11],
            }

    def _llm_prompt(
        self, domain: str, title_norm: str, path_pattern: str, example_url: str
    ) -> str:
        categories = ", ".join(self.rules.categories)
        focus_labels = ", ".join(
            [label for label in self.rules.focus_labels if label != "afk"]
        )
        return (
            "You classify browser activity for personal productivity analytics.\n"
            "Choose one category and one focus_label.\n"
            f"Allowed categories: {categories}.\n"
            f"Allowed focus_label: {focus_labels}.\n"
            "Prefer 'unknown' if uncertain.\n"
            "Return strict JSON only with keys: category, focus_label, confidence, reason_short.\n"
            f"domain={domain}\n"
            f"title={title_norm}\n"
            f"path_pattern={path_pattern}\n"
            f"example_url={example_url}\n"
        )

    def _parse_llm_json(self, payload: str) -> LLMResult | None:
        text = payload.strip()
        if not text:
            return None

        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            text = text[start : end + 1]

        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return None

        category = normalize_text(data.get("category"))
        focus_label = normalize_text(data.get("focus_label"))
        reason_short = _safe_str(data.get("reason_short") or "llm")[:180]
        try:
            confidence = float(data.get("confidence", 0.0))
        except (ValueError, TypeError):
            confidence = 0.0

        if not self._valid_category(category):
            return None
        if not self._valid_focus_label(focus_label):
            return None
        confidence = max(0.0, min(confidence, 1.0))

        return LLMResult(
            category=category,
            focus_label=focus_label,
            confidence=confidence,
            reason_short=reason_short,
        )

    def _run_llm_classification(
        self, domain: str, title_norm: str, path_pattern: str, example_url: str
    ) -> LLMResult | None:
        prompt = self._llm_prompt(domain, title_norm, path_pattern, example_url)
        try:
            response = httpx.post(
                f"{self.settings.ollama_base_url.rstrip('/')}/api/generate",
                json={
                    "model": self.settings.ollama_model,
                    "prompt": prompt,
                    "format": "json",
                    "stream": False,
                    "options": {"temperature": 0.1},
                },
                timeout=self.settings.llm_timeout_seconds,
            )
            response.raise_for_status()
            raw = response.json().get("response", "")
        except (httpx.HTTPError, ValueError, TypeError):
            return None

        return self._parse_llm_json(raw)

    def classify_pending_tabs(self, limit: int) -> dict:
        with self._db_lock:
            self.ensure_fresh()
            if not self.settings.llm_enabled:
                return {"processed": 0, "created": 0, "rows": []}

            rows = self._conn.execute(
                """
                SELECT f.fingerprint_hash, f.domain, f.title_norm, f.path_pattern, f.example_url
                FROM tab_fingerprint f
                JOIN tab_classification_effective c ON c.fingerprint_hash = f.fingerprint_hash
                WHERE c.category = 'unknown'
                ORDER BY f.sample_count DESC
                LIMIT ?
                """,
                [limit],
            ).fetchall()

        processed = 0
        accepted_rows: list[tuple[str, LLMResult]] = []
        for fp, domain, title_norm, path_pattern, example_url in rows:
            processed += 1
            result = self._run_llm_classification(
                domain=domain or "",
                title_norm=title_norm or "",
                path_pattern=path_pattern or "",
                example_url=example_url or "",
            )
            if result is None:
                continue
            if result.confidence < self.settings.llm_confidence_threshold:
                continue
            accepted_rows.append((fp, result))

        if not accepted_rows:
            return {"processed": processed, "created": 0, "rows": []}

        now = datetime.now(UTC).replace(tzinfo=None)
        with self._db_lock:
            for fp, result in accepted_rows:
                self._conn.execute(
                    """
                    INSERT INTO tab_classification_llm (
                      fingerprint_hash, category, focus_label, confidence, reason_short, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(fingerprint_hash) DO UPDATE SET
                      category = excluded.category,
                      focus_label = excluded.focus_label,
                      confidence = excluded.confidence,
                      reason_short = excluded.reason_short,
                      updated_at = excluded.updated_at
                    """,
                    [
                        fp,
                        result.category,
                        result.focus_label,
                        result.confidence,
                        result.reason_short,
                        now,
                    ],
                )
            self._refresh_effective_classifications()

        created_rows = [
            {
                "fingerprint_hash": fp,
                "category": result.category,
                "focus_label": result.focus_label,
                "confidence": round(result.confidence, 3),
                "reason_short": result.reason_short,
                "source": "llm",
            }
            for fp, result in accepted_rows
        ]
        return {
            "processed": processed,
            "created": len(accepted_rows),
            "rows": created_rows,
        }

    def metadata(self) -> dict:
        return {
            "timezone": self.settings.timezone_name,
            "categories": self.rules.categories,
            "focus_labels": self.rules.focus_labels,
            "refresh_interval_seconds": self.settings.refresh_interval_seconds,
            "llm_enabled": self.settings.llm_enabled,
            "default_distraction_seconds": int(
                self.rules.focus_session.get("distraction_seconds", 90)
            ),
        }
