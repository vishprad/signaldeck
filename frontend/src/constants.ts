import type { SignalCoverage } from "./api";

/** Option lists shared by filters and forms. */
export const logLevels = ["DEBUG", "INFO", "WARN", "ERROR", "CRITICAL", "UNKNOWN"] as const;

export const findings = ["normal", "unusual", "diagnostic", "anomaly", "known error", "workload shift", "uncertain"] as const;

export const incidentSeverities = ["low", "medium", "high", "critical"] as const;

export const incidentStatuses = ["open", "investigating", "resolved"] as const;
export type IncidentStatus = (typeof incidentStatuses)[number];
export const incidentStatusLabels: Record<IncidentStatus, string> = {
  open: "Open", investigating: "Investigating", resolved: "Resolved",
};

export const timeWindows = [
  { minutes: 15, label: "Last 15 minutes" },
  { minutes: 60, label: "Last hour" },
  { minutes: 180, label: "Last 3 hours" },
  { minutes: 1440, label: "Last 24 hours" },
] as const;

export const replaySpeeds = [1, 5, 10, 25, 100] as const;

/** Shown until /api/status lists the demo scenarios. */
export const fallbackScenarios: Record<string, string> = { database: "Database connection failure" };

export const signalNames: [keyof SignalCoverage, string][] = [
  ["levels", "levels"], ["status", "status codes"], ["durations", "durations"], ["sizes", "sizes"],
  ["outcomes", "outcomes"], ["integrity", "integrity"], ["markers", "release markers"],
];

/** Page size of the log explorer; a full page means older records may exist. */
export const LOG_PAGE_SIZE = 60;
