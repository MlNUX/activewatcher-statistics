import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import ReactECharts from "echarts-for-react";
import {
  classifyPending,
  createOverride,
  fetchAppFlows,
  fetchClassifications,
  fetchFocusSessions,
  fetchMeta,
  fetchSummary,
  fetchTimeline,
  fetchWorkspaceFlows,
  triggerRefresh
} from "./api";
import {
  ClassificationsResponse,
  FlowsResponse,
  FocusSessionsResponse,
  MetaResponse,
  SummaryResponse,
  TimelineResponse
} from "./types";

type DraftOverride = {
  category: string;
  focus_label: string;
  note: string;
};

type AppliedFilters = {
  from: string;
  to: string;
  stepSeconds: number;
  classificationStatus: string;
};

function localInputValue(date: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function defaultRange(): { from: string; to: string } {
  const now = new Date();
  const from = new Date(now.getTime() - 24 * 60 * 60 * 1000);
  return {
    from: localInputValue(from),
    to: localInputValue(now)
  };
}

function parseInputToIso(raw: string): string | null {
  const parsed = new Date(raw);
  if (Number.isNaN(parsed.getTime())) {
    return null;
  }
  return parsed.toISOString();
}

function validateRange(fromRaw: string, toRaw: string): string | null {
  const fromDate = new Date(fromRaw);
  const toDate = new Date(toRaw);
  if (Number.isNaN(fromDate.getTime()) || Number.isNaN(toDate.getTime())) {
    return "Please enter a valid date range";
  }
  if (fromDate >= toDate) {
    return "'From' must be before 'To'";
  }
  return null;
}

function formatTime(value: string, timezone?: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return "--:--";
  }
  return new Intl.DateTimeFormat(undefined, {
    hour: "2-digit",
    minute: "2-digit",
    timeZone: timezone
  }).format(date);
}

function formatDateTime(value: string, timezone?: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return "-";
  }
  return new Intl.DateTimeFormat(undefined, {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    timeZone: timezone
  }).format(date);
}

function kpiValue(value: number, suffix = "min"): string {
  if (suffix === "count") {
    return `${Math.round(value)}`;
  }
  if (suffix === "per_hour") {
    return value.toFixed(2);
  }
  return `${value.toFixed(1)} ${suffix}`;
}

function App() {
  const initialRangeRef = useRef(defaultRange());
  const [range, setRange] = useState(initialRangeRef.current);
  const [stepSeconds, setStepSeconds] = useState(60);
  const [classificationStatus, setClassificationStatus] = useState("unknown");
  const [appliedFilters, setAppliedFilters] = useState<AppliedFilters>({
    from: initialRangeRef.current.from,
    to: initialRangeRef.current.to,
    stepSeconds: 60,
    classificationStatus: "unknown"
  });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [meta, setMeta] = useState<MetaResponse | null>(null);
  const [summary, setSummary] = useState<SummaryResponse | null>(null);
  const [timeline, setTimeline] = useState<TimelineResponse | null>(null);
  const [focusSessions, setFocusSessions] = useState<FocusSessionsResponse | null>(null);
  const [appFlows, setAppFlows] = useState<FlowsResponse | null>(null);
  const [workspaceFlows, setWorkspaceFlows] = useState<FlowsResponse | null>(null);
  const [classifications, setClassifications] = useState<ClassificationsResponse | null>(null);
  const [overrideDrafts, setOverrideDrafts] = useState<Record<string, DraftOverride>>({});
  const [savingHash, setSavingHash] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [classifying, setClassifying] = useState(false);
  const requestSeqRef = useRef(0);

  const rangeValidationError = useMemo(() => {
    return validateRange(range.from, range.to);
  }, [range.from, range.to]);

  const loadData = useCallback(async () => {
    const fromIso = parseInputToIso(appliedFilters.from);
    const toIso = parseInputToIso(appliedFilters.to);
    if (fromIso === null || toIso === null || new Date(fromIso) >= new Date(toIso)) {
      setError("Please apply a valid date range");
      setLoading(false);
      return;
    }

    const requestId = ++requestSeqRef.current;
    setLoading(true);
    setError(null);
    try {
      const results = await Promise.allSettled([
        fetchMeta(),
        fetchSummary({ from: fromIso, to: toIso, stepSeconds: appliedFilters.stepSeconds }),
        fetchTimeline({ from: fromIso, to: toIso, stepSeconds: appliedFilters.stepSeconds }),
        fetchFocusSessions({ from: fromIso, to: toIso, stepSeconds: appliedFilters.stepSeconds }),
        fetchAppFlows({ from: fromIso, to: toIso }),
        fetchWorkspaceFlows({ from: fromIso, to: toIso }),
        fetchClassifications(appliedFilters.classificationStatus)
      ]);

      if (requestId !== requestSeqRef.current) {
        return;
      }

      const [metaResult, summaryResult, timelineResult, focusResult, appFlowResult, workspaceFlowResult, classificationResult] =
        results;
      const failedSections: string[] = [];

      if (metaResult.status === "fulfilled") {
        setMeta(metaResult.value);
      } else {
        failedSections.push("meta");
      }

      if (summaryResult.status === "fulfilled") {
        setSummary(summaryResult.value);
      } else {
        failedSections.push("summary");
      }

      if (timelineResult.status === "fulfilled") {
        setTimeline(timelineResult.value);
      } else {
        failedSections.push("timeline");
      }

      if (focusResult.status === "fulfilled") {
        setFocusSessions(focusResult.value);
      } else {
        failedSections.push("focus sessions");
      }

      if (appFlowResult.status === "fulfilled") {
        setAppFlows(appFlowResult.value);
      } else {
        failedSections.push("app flows");
      }

      if (workspaceFlowResult.status === "fulfilled") {
        setWorkspaceFlows(workspaceFlowResult.value);
      } else {
        failedSections.push("workspace flows");
      }

      if (classificationResult.status === "fulfilled") {
        setClassifications(classificationResult.value);
      } else {
        failedSections.push("classifications");
      }

      if (failedSections.length > 0) {
        setError(`Some sections failed to load: ${failedSections.join(", ")}`);
      }
    } catch (err) {
      if (requestId === requestSeqRef.current) {
        setError(err instanceof Error ? err.message : "Unknown error while loading data");
      }
    } finally {
      if (requestId === requestSeqRef.current) {
        setLoading(false);
      }
    }
  }, [appliedFilters]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const categoryPieOption = useMemo(() => {
    if (!summary) {
      return {};
    }
    return {
      tooltip: { trigger: "item" },
      series: [
        {
          type: "pie",
          radius: ["35%", "72%"],
          label: { formatter: "{b}: {d}%" },
          data: summary.category_breakdown.map((item) => ({
            name: item.label,
            value: item.minutes
          }))
        }
      ]
    };
  }, [summary]);

  const topAppsOption = useMemo(() => {
    if (!summary) {
      return {};
    }
    const items = [...summary.top_apps].reverse();
    return {
      grid: { left: 120, right: 24, top: 20, bottom: 30 },
      xAxis: { type: "value", name: "minutes" },
      yAxis: {
        type: "category",
        data: items.map((item) => item.app),
        axisLabel: { fontSize: 11 }
      },
      series: [
        {
          type: "bar",
          data: items.map((item) => item.minutes),
          itemStyle: {
            borderRadius: [4, 4, 4, 4]
          }
        }
      ]
    };
  }, [summary]);

  const timelineOption = useMemo(() => {
    if (!timeline) {
      return {};
    }
    const focusOrder = ["focused", "neutral", "distracting", "afk", "unknown"];
    const mapping: Record<string, number> = {
      focused: 4,
      neutral: 3,
      system: 3,
      distracting: 2,
      afk: 1,
      unknown: 0
    };

    return {
      grid: { left: 42, right: 24, top: 20, bottom: 45 },
      tooltip: {
        trigger: "axis",
        formatter: (params: Array<{ dataIndex: number }>) => {
          const idx = params[0]?.dataIndex ?? 0;
          const point = timeline.points[idx];
          const hhmm = formatTime(point.ts, meta?.timezone);
          return `${hhmm}<br/>${point.category} (${point.focus_label})<br/>${point.app ?? "-"}<br/>Workspace: ${point.workspace ?? "-"}`;
        }
      },
      xAxis: {
        type: "category",
        boundaryGap: false,
        data: timeline.points.map((point) => formatTime(point.ts, meta?.timezone)),
        axisLabel: { interval: Math.max(1, Math.floor(timeline.points.length / 12)) }
      },
      yAxis: {
        type: "value",
        min: 0,
        max: 4,
        axisLabel: {
          formatter: (value: number) => focusOrder[4 - value] ?? ""
        }
      },
      series: [
        {
          type: "line",
          smooth: false,
          symbol: "none",
          lineStyle: { width: 2 },
          areaStyle: { opacity: 0.08 },
          data: timeline.points.map((point) => mapping[point.focus_label] ?? 0)
        }
      ]
    };
  }, [meta?.timezone, timeline]);

  const appSankeyOption = useMemo(() => {
    if (!appFlows || appFlows.transitions.length === 0) {
      return {};
    }
    const nodes = Array.from(
      new Set(appFlows.transitions.flatMap((item) => [item.from, item.to]))
    ).map((name) => ({ name }));
    return {
      tooltip: { trigger: "item" },
      series: [
        {
          type: "sankey",
          data: nodes,
          links: appFlows.transitions.map((item) => ({
            source: item.from,
            target: item.to,
            value: item.count
          })),
          emphasis: { focus: "adjacency" },
          lineStyle: { color: "gradient", curveness: 0.45 }
        }
      ]
    };
  }, [appFlows]);

  const workspaceFlowOption = useMemo(() => {
    if (!workspaceFlows) {
      return {};
    }
    const rows = workspaceFlows.transitions.slice(0, 10).map((item) => ({
      label: `${item.from} -> ${item.to}`,
      count: item.count
    }));
    return {
      grid: { left: 100, right: 24, top: 20, bottom: 30 },
      xAxis: { type: "value", name: "count" },
      yAxis: { type: "category", data: rows.map((row) => row.label) },
      series: [
        {
          type: "bar",
          data: rows.map((row) => row.count)
        }
      ]
    };
  }, [workspaceFlows]);

  const onSaveOverride = async (fingerprintHash: string) => {
    const draft = overrideDrafts[fingerprintHash];
    if (!draft) {
      return;
    }
    setSavingHash(fingerprintHash);
    try {
      await createOverride({
        fingerprint_hash: fingerprintHash,
        category: draft.category,
        focus_label: draft.focus_label,
        note: draft.note
      });
      const refreshed = await fetchClassifications(appliedFilters.classificationStatus);
      setClassifications(refreshed);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save override");
    } finally {
      setSavingHash(null);
    }
  };

  const onRunLLM = async () => {
    setClassifying(true);
    try {
      await classifyPending(30);
      const refreshed = await fetchClassifications(appliedFilters.classificationStatus);
      setClassifications(refreshed);
    } catch (err) {
      setError(err instanceof Error ? err.message : "LLM classification failed");
    } finally {
      setClassifying(false);
    }
  };

  const onRefreshEtl = async () => {
    setRefreshing(true);
    setError(null);
    try {
      await triggerRefresh();
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Refresh failed");
    } finally {
      setRefreshing(false);
    }
  };

  const onApplyFilters = () => {
    const validationError = validateRange(range.from, range.to);
    if (validationError !== null) {
      setError(validationError);
      return;
    }
    setAppliedFilters({
      from: range.from,
      to: range.to,
      stepSeconds,
      classificationStatus
    });
  };

  return (
    <div className="page">
      <header className="topbar">
        <div>
          <p className="eyebrow">ActiveWatcher Insights</p>
          <h1>Focus, distraction and workflow analytics</h1>
          <p className="subtext">
            Times shown in {meta?.timezone ?? "Europe/Berlin"} | step {appliedFilters.stepSeconds}s | LLM {meta?.llm_enabled ? "enabled" : "disabled"}
          </p>
        </div>
        <div className="actions">
          <button className="action" onClick={() => void onRefreshEtl()} disabled={refreshing || loading}>
            Refresh ETL
          </button>
          <button className="action accent" onClick={() => void onRunLLM()} disabled={!meta?.llm_enabled || classifying}>
            Classify Unknown (LLM)
          </button>
        </div>
      </header>

      <section className="panel controls">
        <label>
          From
          <input type="datetime-local" value={range.from} onChange={(event) => setRange((prev) => ({ ...prev, from: event.target.value }))} />
        </label>
        <label>
          To
          <input type="datetime-local" value={range.to} onChange={(event) => setRange((prev) => ({ ...prev, to: event.target.value }))} />
        </label>
        <label>
          Step
          <select value={stepSeconds} onChange={(event) => setStepSeconds(Number(event.target.value))}>
            <option value={60}>60s</option>
            <option value={120}>120s</option>
            <option value={300}>300s</option>
          </select>
        </label>
        <label>
          Classification View
          <select value={classificationStatus} onChange={(event) => setClassificationStatus(event.target.value)}>
            <option value="unknown">unknown</option>
            <option value="all">all</option>
            <option value="manual">manual</option>
            <option value="rule">rule</option>
            <option value="llm">llm</option>
          </select>
        </label>
        <button className="action accent" onClick={onApplyFilters} disabled={rangeValidationError !== null || loading}>
          Apply
        </button>
      </section>

      {rangeValidationError && <div className="error">{rangeValidationError}</div>}

      {error && <div className="error">{error}</div>}
      {loading && <div className="panel">Loading analytics...</div>}

      {!loading && summary && (
        <>
          <section className="kpis">
            <article className="kpi-card">
              <h3>Focused Time</h3>
              <p>{kpiValue(summary.kpis.focus_minutes)}</p>
            </article>
            <article className="kpi-card">
              <h3>Time To Distraction</h3>
              <p>{kpiValue(summary.kpis.avg_time_to_distraction_minutes)}</p>
            </article>
            <article className="kpi-card">
              <h3>Deep Work Sessions</h3>
              <p>{kpiValue(summary.kpis.deep_work_sessions, "count")}</p>
            </article>
            <article className="kpi-card">
              <h3>Context Switches / h</h3>
              <p>{kpiValue(summary.kpis.context_switches_per_hour, "per_hour")}</p>
            </article>
            <article className="kpi-card">
              <h3>Distracting Time</h3>
              <p>{kpiValue(summary.kpis.distracting_minutes)}</p>
            </article>
            <article className="kpi-card">
              <h3>AFK</h3>
              <p>{kpiValue(summary.kpis.afk_minutes)}</p>
            </article>
          </section>

          <section className="grid two">
            <article className="panel chart-panel">
              <h2>Category breakdown</h2>
              <ReactECharts option={categoryPieOption} style={{ height: 320 }} />
            </article>
            <article className="panel chart-panel">
              <h2>Top apps</h2>
              <ReactECharts option={topAppsOption} style={{ height: 320 }} />
            </article>
          </section>

          <section className="grid one">
            <article className="panel chart-panel">
              <h2>Attention timeline</h2>
              <ReactECharts option={timelineOption} style={{ height: 340 }} />
            </article>
          </section>

          <section className="grid two">
            <article className="panel chart-panel">
              <h2>App transition flow</h2>
              <ReactECharts option={appSankeyOption} style={{ height: 360 }} />
            </article>
            <article className="panel chart-panel">
              <h2>Workspace transitions</h2>
              <ReactECharts option={workspaceFlowOption} style={{ height: 360 }} />
            </article>
          </section>
        </>
      )}

      <section className="panel">
        <h2>Focus sessions</h2>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Start</th>
                <th>End</th>
                <th>Duration</th>
                <th>End reason</th>
                <th>Switches</th>
                <th>Start app</th>
                <th>End app</th>
              </tr>
            </thead>
            <tbody>
              {(focusSessions?.sessions ?? []).slice(0, 30).map((session) => (
                <tr key={`${session.start_ts}-${session.end_ts}`}>
                  <td>{formatDateTime(session.start_ts, meta?.timezone)}</td>
                  <td>{formatDateTime(session.end_ts, meta?.timezone)}</td>
                  <td>{session.duration_minutes.toFixed(1)}m</td>
                  <td>{session.end_reason}</td>
                  <td>{session.switches}</td>
                  <td>{session.start_app ?? "-"}</td>
                  <td>{session.end_app ?? "-"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section className="panel">
        <h2>Tab classification review ({classifications?.total ?? 0})</h2>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Domain</th>
                <th>Title</th>
                <th>Samples</th>
                <th>Minutes</th>
                <th>Current</th>
                <th>Source</th>
                <th>Override category</th>
                <th>Override focus</th>
                <th>Note</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {(classifications?.rows ?? []).slice(0, 80).map((row) => {
                const draft = overrideDrafts[row.fingerprint_hash] ?? {
                  category: row.category,
                  focus_label: row.focus_label,
                  note: ""
                };
                return (
                  <tr key={row.fingerprint_hash}>
                    <td>{row.domain || "-"}</td>
                    <td>{row.title_norm || row.path_pattern || "-"}</td>
                    <td>{row.sample_count}</td>
                    <td>{row.observed_minutes.toFixed(1)}</td>
                    <td>
                      {row.category} / {row.focus_label}
                    </td>
                    <td>
                      {row.source} ({row.confidence.toFixed(2)})
                    </td>
                    <td>
                      <select
                        value={draft.category}
                        onChange={(event) =>
                          setOverrideDrafts((prev) => ({
                            ...prev,
                            [row.fingerprint_hash]: {
                              ...draft,
                              category: event.target.value
                            }
                          }))
                        }
                      >
                        {(meta?.categories ?? []).map((category) => (
                          <option key={category} value={category}>
                            {category}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td>
                      <select
                        value={draft.focus_label}
                        onChange={(event) =>
                          setOverrideDrafts((prev) => ({
                            ...prev,
                            [row.fingerprint_hash]: {
                              ...draft,
                              focus_label: event.target.value
                            }
                          }))
                        }
                      >
                        {(meta?.focus_labels ?? []).filter((label) => label !== "afk").map((label) => (
                          <option key={label} value={label}>
                            {label}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td>
                      <input
                        type="text"
                        value={draft.note}
                        onChange={(event) =>
                          setOverrideDrafts((prev) => ({
                            ...prev,
                            [row.fingerprint_hash]: {
                              ...draft,
                              note: event.target.value
                            }
                          }))
                        }
                      />
                    </td>
                    <td>
                      <button
                        className="action"
                        disabled={savingHash === row.fingerprint_hash}
                        onClick={() => void onSaveOverride(row.fingerprint_hash)}
                      >
                        Save
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
}

export default App;
