/** Types and display helpers for `/automations` (backend: `apps/automations`). */

import { formatDistanceToNowStrict } from "date-fns";

/** `lost` is computed by the backend: still running, but silent past its timeout. */
export type AutomationStatus = "running" | "passed" | "failed" | "skipped" | "lost";

export type RunSummary = {
  number: number;
  title: string;
  status: AutomationStatus;
  started_at: string;
  ended_at: string | null;
};

export type Automation = {
  name: string;
  created_at: string;
  last_event_at: string | null;
  run_count: number;
  last_run: RunSummary | null;
};

export type AutomationStep = {
  id: number;
  name: string;
  order: number;
  status: AutomationStatus;
  message: string;
  link: string;
  expected_minutes: number | null;
  started_at: string | null;
  ended_at: string | null;
  duration_seconds: number | null;
};

export type AutomationStepDetail = AutomationStep & {
  automation: string;
  run_number: number;
  run_title: string;
  log: string;
};

export type AutomationRun = RunSummary & {
  id: number;
  run_id: string;
  url: string;
  message: string;
  timeout_minutes: number;
  last_event_at: string;
  steps: AutomationStep[];
};

export type RunPage = {
  count: number;
  any_running: boolean;
  results: AutomationRun[];
};

export const STATUS_LABELS: Record<AutomationStatus, string> = {
  running: "Running",
  passed: "Passed",
  failed: "Failed",
  skipped: "Skipped",
  lost: "Lost",
};

/** Soft pill, for badges. */
export const STATUS_BADGE: Record<AutomationStatus, string> = {
  running: "bg-sky-500/10 text-sky-700 dark:text-sky-400",
  passed: "bg-emerald-500/10 text-emerald-700 dark:text-emerald-400",
  failed: "bg-destructive/10 text-destructive",
  skipped: "bg-muted text-muted-foreground",
  lost: "bg-amber-500/10 text-amber-700 dark:text-amber-400",
};

/** Solid block, for the stage grid. */
export const STATUS_BLOCK: Record<AutomationStatus, string> = {
  running: "bg-sky-500 text-white animate-pulse",
  passed: "bg-emerald-600 text-white",
  failed: "bg-red-600 text-white",
  skipped: "bg-muted text-muted-foreground",
  lost: "bg-amber-500 text-white",
};

export function formatDuration(seconds: number | null): string {
  if (seconds === null) return "—";
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ${seconds % 60}s`;
  return `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
}

export function formatTime(iso: string | null): string {
  return iso ? new Date(iso).toLocaleString() : "—";
}

export function timeAgo(iso: string | null): string {
  return iso ? formatDistanceToNowStrict(new Date(iso), { addSuffix: true }) : "—";
}

/**
 * Columns of the stage view: every step name across the runs shown, in order
 * of first appearance. Runs are merged newest first, and a name a run adds is
 * slotted in right after the step that preceded it in that run — so a step
 * introduced mid-pipeline lands mid-grid, not at the end.
 */
export function stageColumns(runs: AutomationRun[]): string[] {
  const columns: string[] = [];
  for (const run of runs) {
    let previous = -1;
    for (const step of [...run.steps].sort((a, b) => a.order - b.order)) {
      const index = columns.indexOf(step.name);
      if (index === -1) {
        columns.splice(previous + 1, 0, step.name);
        previous += 1;
      } else {
        previous = index;
      }
    }
  }
  return columns;
}

/** The backend's `detail`, else the HTTP summary. */
export function errorText(error: Error): string {
  const detail = (error as { payload?: { detail?: unknown } }).payload?.detail;
  return typeof detail === "string" ? detail : error.message;
}
