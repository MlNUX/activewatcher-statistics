import axios from "axios";
import {
  ClassificationsResponse,
  ClassifyPendingResponse,
  FlowsResponse,
  FocusSessionsResponse,
  MetaResponse,
  SummaryResponse,
  TimelineResponse
} from "./types";

const api = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000",
  headers: (() => {
    const apiKey = (import.meta.env.VITE_API_KEY ?? "").trim();
    return apiKey ? { "X-API-Key": apiKey } : undefined;
  })()
});

export interface RangeInput {
  from: string;
  to: string;
  stepSeconds?: number;
}

function rangeParams(range: RangeInput): Record<string, string | number> {
  return {
    from: range.from,
    to: range.to,
    step_seconds: range.stepSeconds ?? 60
  };
}

export async function fetchMeta(): Promise<MetaResponse> {
  const { data } = await api.get<MetaResponse>("/api/meta");
  return data;
}

export async function fetchSummary(range: RangeInput): Promise<SummaryResponse> {
  const { data } = await api.get<SummaryResponse>("/api/summary", {
    params: rangeParams(range)
  });
  return data;
}

export async function fetchTimeline(range: RangeInput): Promise<TimelineResponse> {
  const { data } = await api.get<TimelineResponse>("/api/timeline", {
    params: rangeParams(range)
  });
  return data;
}

export async function fetchFocusSessions(range: RangeInput): Promise<FocusSessionsResponse> {
  const { data } = await api.get<FocusSessionsResponse>("/api/focus/sessions", {
    params: rangeParams(range)
  });
  return data;
}

export async function fetchAppFlows(range: RangeInput): Promise<FlowsResponse> {
  const { data } = await api.get<FlowsResponse>("/api/flows/apps", {
    params: {
      from: range.from,
      to: range.to,
      limit: 30
    }
  });
  return data;
}

export async function fetchWorkspaceFlows(range: RangeInput): Promise<FlowsResponse> {
  const { data } = await api.get<FlowsResponse>("/api/flows/workspaces", {
    params: {
      from: range.from,
      to: range.to,
      limit: 30
    }
  });
  return data;
}

export async function fetchClassifications(status: string, limit = 150): Promise<ClassificationsResponse> {
  const { data } = await api.get<ClassificationsResponse>("/api/tabs/classifications", {
    params: { status, limit, offset: 0 }
  });
  return data;
}

export async function createOverride(payload: {
  fingerprint_hash: string;
  category: string;
  focus_label: string;
  note: string;
}): Promise<void> {
  await api.post("/api/tabs/classifications/override", payload);
}

export async function classifyPending(limit = 30): Promise<ClassifyPendingResponse> {
  const { data } = await api.post<ClassifyPendingResponse>("/api/llm/classify-pending", { limit });
  return data;
}

export async function triggerRefresh(): Promise<void> {
  await api.post("/api/admin/refresh");
}
