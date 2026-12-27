export type Mode = "all" | "live" | "demo" | "historical" | "replay";
export const modes: Record<Mode, string> = {
  all: "All activity", live: "Live monitoring", demo: "Demonstration",
  historical: "Historical", replay: "Replay",
};

export interface LogEvent {
  id: number; ts: number; service: string; severity: string; message: string;
  raw: string; template: string; mode: Mode; format: string; verdict: string;
  trace: string; duration: number | null; reason: string; score: number; parameters: string;
}

export interface Incident {
  id: number; title: string; service: string; severity: string; status: string;
  started: number; updated: number; count: number; mode: Mode; family: string;
}

export interface Citation {
  id: string; title: string; heading: string; text: string; url: string; rank: number;
}

export interface Analysis {
  summary: string; hypothesis: string; next_check: string; evidence: string[]; sources: string[];
}

export interface Detail extends Incident {
  events: LogEvent[]; context: LogEvent[];
  analysis: { analysis: Analysis; sources: Citation[]; retrieval: string } | null;
}

export interface Match extends Incident {
  similarity: number; method: string; sample: string; possible_cause: string;
}

export interface Bucket { ts: number; logs: number; errors: number; anomalies: number }
export interface Service extends Omit<Bucket, "ts"> { service: string }
export interface Dashboard {
  start: number; end: number; bucket_width: number; chart: Bucket[]; services: Service[];
  events: number; errors: number; anomalies: number; open_incidents: number;
  ingested_per_minute: number; incidents: Incident[];
}

export interface Status {
  demo: { active: boolean; scenario: string; session: string; requests_remaining: number; scenarios: Record<string, string> };
  replay: { active: boolean; remaining: number; total: number; speed: number };
  ollama: { generation: boolean; embeddings: boolean; model: string };
  live_sources: number; live_detector: "adaptive" | "rolling" | "baseline";
  /** Hosted public demo: sources, imports and replay are turned off. */
  public_demo?: boolean;
}

export interface SignalCoverage {
  records: number; levels: number; status: number; durations: number; sizes: number;
  outcomes: number; integrity: number; markers: number;
}

export interface Source {
  id: number; path: string; label: string; mode: Mode; active: number; state: string; created: number;
  signals?: SignalCoverage;
}

export interface AssistantResponse {
  answer: string; analysis: Analysis | null; generation: string | null; retrieval?: string;
  rows: Record<string, string | number | null>[]; sources: Citation[]; similar: Match[];
  trace: { tool: string; records: number; elapsed_ms: number; result: string; status?: string }[];
  query: { sql: string; parameters: unknown[] } | null;
}

export interface Metric {
  precision: number; recall: number; f1: number; false_positive_rate: number; confusion_matrix: number[][];
}
interface DetectionCounts { true_positives: number; false_positives: number; misses: number }
interface IncidentPairs {
  incorrect_merges_pairs: number; incorrect_splits_pairs: number; unlinked_expected_events: number;
}
interface SessionEvaluation {
  declared_error_signals?: DetectionCounts; statistical_signals?: DetectionCounts;
  diagnostic_signals?: DetectionCounts; any_observed_signal?: DetectionCounts;
}
interface ExplanationEvaluation {
  cases: number; factual_quotes: number; observation_correct: number; cause_supported: number;
  check_correct: number; irrelevant_check: number;
}
interface RankedEvaluation { cases: number; top_one: number; top_three: number; mean_reciprocal_rank: number }
interface Confusion extends DetectionCounts { precision: number | null; recall: number | null; f1: number | null; false_positive_rate: number | null }
type Arm = "baseline" | "rolling" | "adaptive";
export interface Evaluation {
  adaptive_detection: {
    independent_capture: Record<Arm, { incident: Confusion; failure_episodes: number; episodes_linked_to_incidents: number }>;
    resources: Record<Arm, { events_per_second: number; per_event_ms: number; peak_rss_mib: number }>;
    promotion: { checks: Record<string, boolean>; promote: boolean };
  } | null;
  fresh_holdout: { arms: Record<Arm, { aggregate: Confusion }> } | null;
  ml: {
    dataset: string; selected_on_validation: string; scope: string;
    partitions: Record<string, { blocks: number; anomalies: number; groups: number }>;
    models: Record<string, { test: Metric; validation: Metric; threshold: number; test_inference_ms: number }>;
    test_error_profiles: Record<string, Record<string, number>[]>;
    split_method?: string;
    pre_hash_overlap?: Record<string, Record<string, { signatures_across_partitions: number; test_blocks_sharing_signature: number }>>;
    original_split?: { selected_on_validation: string; models: Record<string, { test: Metric }> };
  } | null;
  rag: {
    queries: number; retrieval: Record<string, { recall_at_3: number; mrr: number; ndcg_at_3: number }>;
    scope?: string; llm_scope?: string;
    llm?: Record<string, { cases: number; returned: number; valid_citations: number; expected_concept: number }>;
  } | null;
  system: { measurements: Record<string, number>; unit_notes: Record<string, string>; workload?: string; limitations?: string[] } | null;
  live: {
    controlled: {
      events: number; statistical_anomaly: DetectionCounts; declared_error: DetectionCounts;
      incorrect_merges_pairs: number; incorrect_splits_pairs: number; unlinked_expected_events: number;
      cross_source_merge_pairs: number;
    };
    mixed_incidents?: IncidentPairs;
    hadoop?: SessionEvaluation & {
      jobs?: number; externally_labelled_fault_runs?: number;
      fault_run_observability?: { matching_succeeded_history_filename: number };
    };
    openstack?: SessionEvaluation & { instances?: number; labelled_fault_instances?: number };
  } | null;
  job_models?: {
    jobs: number; campaigns: number; scope: string;
    models: Record<string, DetectionCounts & { f1: number | null }>;
  } | null;
  investigation: {
    retrieval: Record<string, RankedEvaluation>;
    similarity: RankedEvaluation & { irrelevant_results_for_unrelated_query: number };
    queries: { cases: number; correct: number };
    explanations: Record<string, ExplanationEvaluation>;
    fresh_explanations?: Record<string, ExplanationEvaluation>;
    fresh_cause_agreement?: { cases?: number; identical_hypotheses?: number };
  } | null;
}

export async function api<T>(path: string, body?: unknown, method = "POST", signal?: AbortSignal): Promise<T> {
  const upload = body instanceof FormData;
  const response = await fetch("/api" + path, body === undefined ? { signal } : {
    method, headers: upload ? {} : { "Content-Type": "application/json" },
    body: upload ? body : JSON.stringify(body), signal,
  });
  if (!response.ok) {
    const value = await response.json().catch(() => ({}));
    throw new Error(typeof value.detail === "string" ? value.detail : "Check the request or reconnect to SignalDeck.");
  }
  return response.json();
}

export function params(values: Record<string, string | number | undefined>) {
  return "?" + new URLSearchParams(Object.entries(values).filter(([, value]) => value !== "" && value !== undefined)
    .map(([key, value]) => [key, String(value)])).toString();
}

export const clock = (timestamp: number) => new Date(timestamp * 1000)
  .toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
export const shortTime = (timestamp: number) => new Date(timestamp * 1000)
  .toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
export const dateTime = (timestamp: number) => new Date(timestamp * 1000)
  .toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
export const id = (value: number) => "INC-" + String(value).padStart(4, "0");
export const number = (value: number) => value.toLocaleString("en-IN");
export const percent = (value: number) => (value * 100).toFixed(1) + "%";
