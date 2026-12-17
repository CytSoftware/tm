/** Types and display helpers for `/automations` (backend: `apps/automations`). */

import { format, formatDistanceToNowStrict } from "date-fns";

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

/** Every status, in legend order. */
export const STATUSES: AutomationStatus[] = ["passed", "failed", "running", "skipped", "lost"];

/** What each status means, for the legend and tooltips. */
export const STATUS_HINTS: Record<AutomationStatus, string> = {
  running: "In progress",
  passed: "Finished without errors",
  failed: "Finished with an error",
  skipped: "Did not need to run",
  lost: "Stopped reporting before it finished",
};

/** Soft pill, for badges. */
export const STATUS_BADGE: Record<AutomationStatus, string> = {
  running: "bg-sky-500/10 text-sky-700 dark:text-sky-400",
  passed: "bg-emerald-500/10 text-emerald-700 dark:text-emerald-400",
  failed: "bg-red-500/10 text-red-700 dark:text-red-400",
  skipped: "bg-muted text-muted-foreground",
  lost: "bg-amber-500/10 text-amber-700 dark:text-amber-400",
};

/** Tinted tile with a status-coloured border: the stage grid's blocks and the runs strip. */
export const STATUS_TILE: Record<AutomationStatus, string> = {
  running: "border-sky-500/50 bg-sky-500/10 text-sky-800 dark:text-sky-200",
  passed: "border-emerald-500/40 bg-emerald-500/10 text-emerald-800 dark:text-emerald-200",
  failed: "border-red-500/60 bg-red-500/15 text-red-800 dark:text-red-200",
  skipped: "border-dashed border-muted-foreground/40 bg-muted/60 text-muted-foreground",
  lost: "border-amber-500/60 bg-amber-500/15 text-amber-800 dark:text-amber-200",
};

/** The icon's colour, on its own. */
export const STATUS_ICON_COLOR: Record<AutomationStatus, string> = {
  running: "text-sky-600 dark:text-sky-400",
  passed: "text-emerald-600 dark:text-emerald-400",
  failed: "text-red-600 dark:text-red-400",
  skipped: "text-muted-foreground",
  lost: "text-amber-600 dark:text-amber-400",
};

export function formatDuration(seconds: number | null): string {
  if (seconds === null) return "—";
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ${seconds % 60}s`;
  return `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
}

export function formatTime(iso: string | null): string {
  return iso ? format(new Date(iso), "d MMM yyyy, HH:mm:ss") : "—";
}

export function timeAgo(iso: string | null): string {
  return iso ? formatDistanceToNowStrict(new Date(iso), { addSuffix: true }) : "—";
}

/**
 * A run's total time in seconds, as of `now` (ms): to its end, to its last
 * event when lost (the last time anything was heard), else still counting.
 */
export function runDuration(run: AutomationRun, now: number): number {
  const end = run.ended_at ?? (run.status === "lost" ? run.last_event_at : null);
  const endMs = end ? new Date(end).getTime() : now;
  return Math.max(0, Math.round((endMs - new Date(run.started_at).getTime()) / 1000));
}

export function isUrl(value: string): boolean {
  return /^https?:\/\//i.test(value);
}

/** Log lines worth highlighting: errors, failures, tracebacks. */
const ERROR_LINE = /\b(error|errors|fail|failed|failure|fatal|exception|traceback|panic)\b|[✗✖]/i;

export function isErrorLine(line: string): boolean {
  return ERROR_LINE.test(line);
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
