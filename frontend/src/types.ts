export type FocusLabel = "focused" | "neutral" | "distracting" | "system" | "unknown" | "afk";

export interface TimeRange {
  from: string;
  to: string;
  timezone: string;
}

export interface SummaryResponse {
  range: TimeRange;
  kpis: {
    focus_minutes: number;
    distracting_minutes: number;
    neutral_minutes: number;
    afk_minutes: number;
    unknown_minutes: number;
    total_active_minutes: number;
    deep_work_sessions: number;
    avg_time_to_distraction_minutes: number;
    context_switches_per_hour: number;
  };
  category_breakdown: Array<{
    label: string;
    minutes: number;
    share: number;
  }>;
  top_apps: Array<{
    app: string;
    minutes: number;
  }>;
}

export interface TimelinePoint {
  ts: string;
  category: string;
  focus_label: FocusLabel;
  app: string | null;
  workspace: string | null;
  source: string;
}

export interface TimelineResponse {
  range: TimeRange;
  step_seconds: number;
  points: TimelinePoint[];
}

export interface FocusSession {
  start_ts: string;
  end_ts: string;
  duration_minutes: number;
  end_reason: string;
  switches: number;
  start_workspace?: string | null;
  end_workspace?: string | null;
  start_app?: string | null;
  end_app?: string | null;
}

export interface FocusSessionsResponse {
  range: TimeRange;
  sessions: FocusSession[];
}

export interface FlowsResponse {
  range: TimeRange;
  transitions: Array<{ from: string; to: string; count: number }>;
  sequences: Array<{ sequence: string; count: number }>;
}

export interface ClassificationRow {
  fingerprint_hash: string;
  domain: string;
  title_norm: string;
  path_pattern: string;
  example_url: string;
  sample_count: number;
  observed_minutes: number;
  category: string;
  focus_label: FocusLabel;
  source: string;
  confidence: number;
  reason_short: string;
}

export interface ClassificationsResponse {
  rows: ClassificationRow[];
  total: number;
}

export interface MetaResponse {
  timezone: string;
  categories: string[];
  focus_labels: FocusLabel[];
  refresh_interval_seconds: number;
  llm_enabled: boolean;
  default_distraction_seconds: number;
}

export interface ClassifyPendingResponse {
  processed: number;
  created: number;
  rows: Array<{
    fingerprint_hash: string;
    category: string;
    focus_label: FocusLabel;
    confidence: number;
    reason_short: string;
    source: string;
  }>;
}
