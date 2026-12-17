"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowDownToLine, Check, Copy, ExternalLink, TriangleAlert } from "lucide-react";
import { StatusBadge, StatusIcon } from "@/components/automations/status";
import { Button } from "@/components/ui/button";
import { Sheet, SheetBody, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { apiFetch } from "@/lib/api";
import { automationStepKey } from "@/lib/query-keys";
import {
  errorText,
  formatDuration,
  formatTime,
  isErrorLine,
  isUrl,
  timeAgo,
  type AutomationRun,
  type AutomationStep,
  type AutomationStepDetail,
} from "@/lib/automations";
import { cn } from "@/lib/utils";

const POLL_MS = 15_000;

export type StepSelection = { step: AutomationStep; run: AutomationRun };

/** A step's details and log, in the right-hand sheet. Polls while the step runs. */
export function StepSheet({ selection, onClose }: { selection: StepSelection | null; onClose: () => void }) {
  const stepId = selection?.step.id ?? null;
  const detail = useQuery({
    queryKey: automationStepKey(stepId ?? 0),
    queryFn: () => apiFetch<AutomationStepDetail>(`/api/automations/steps/${stepId}/`),
    enabled: stepId !== null,
    refetchInterval: (q) => (q.state.data?.status === "running" ? POLL_MS : false),
  });
  // The grid's copy is the fallback while the detail (with the log) loads.
  const step = detail.data ?? selection?.step;
  const run = selection?.run;

  return (
    <Sheet open={selection !== null} onOpenChange={(open) => !open && onClose()}>
      <SheetContent side="right" showCloseButton className="w-full sm:w-[min(44rem,92vw)]">
        {step && run && (
          <>
            <SheetHeader className="gap-1.5 border-b pr-12">
              <div className="flex min-w-0 items-center gap-2">
                <StatusIcon status={step.status} className="size-[18px]" />
                <SheetTitle className="min-w-0 truncate font-mono text-[15px] font-semibold">{step.name}</SheetTitle>
              </div>
              <SheetDescription className="flex flex-wrap items-center gap-x-1.5">
                <span>
                  Run #{run.number}
                  {run.title && <> · {run.title}</>}
                </span>
                {run.url && (
                  <>
                    <span aria-hidden>·</span>
                    <a href={run.url} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-foreground underline-offset-4 hover:underline">
                      Open run <ExternalLink className="size-3" aria-hidden />
                    </a>
                  </>
                )}
              </SheetDescription>
            </SheetHeader>
            <SheetBody className="flex flex-col gap-5 p-4">
              <dl className="grid shrink-0 grid-cols-2 gap-x-4 gap-y-3 text-[12px] sm:grid-cols-4">
                <Field label="Status">
                  <StatusBadge status={step.status} />
                </Field>
                <Field label="Duration">
                  <span className="tabular-nums">{formatDuration(step.duration_seconds)}</span>
                  {step.expected_minutes !== null && <span className="text-muted-foreground"> · ~{step.expected_minutes}m expected</span>}
                </Field>
                <Field label="Started">
                  <Time iso={step.started_at} />
                </Field>
                <Field label="Ended">
                  <Time iso={step.ended_at} />
                </Field>
              </dl>

              {step.message && (
                <section className="shrink-0">
                  <h3 className="mb-1.5 text-[11px] font-medium uppercase tracking-wide text-muted-foreground">Message</h3>
                  <p
                    className={cn(
                      "rounded-md border px-3 py-2 text-[13px] whitespace-pre-wrap break-words",
                      step.status === "failed" ? "border-red-500/40 bg-red-500/10 text-red-800 dark:text-red-200" : "bg-muted/40",
                    )}
                  >
                    {step.message}
                  </p>
                </section>
              )}

              {step.link && (
                <section className="shrink-0">
                  <h3 className="mb-1.5 text-[11px] font-medium uppercase tracking-wide text-muted-foreground">Link</h3>
                  {isUrl(step.link) ? (
                    <a href={step.link} target="_blank" rel="noopener noreferrer" className="inline-flex max-w-full items-center gap-1 text-[13px] break-all text-primary underline underline-offset-4">
                      {step.link}
                      <ExternalLink className="size-3 shrink-0" aria-hidden />
                    </a>
                  ) : (
                    <div className="flex max-w-full items-center gap-1.5">
                      <code className="min-w-0 truncate rounded bg-muted px-1.5 py-1 font-mono text-[12px]" title={step.link}>{step.link}</code>
                      <CopyButton text={step.link} label="Copy link" />
                    </div>
                  )}
                </section>
              )}

              <section className="flex min-h-72 flex-1 flex-col gap-1.5">
                {detail.isError ? (
                  <p role="alert" className="text-sm text-destructive">Couldn’t load the log: {errorText(detail.error)}</p>
                ) : !detail.data ? (
                  <>
                    <h3 className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">Log</h3>
                    <p role="status" className="text-[13px] text-muted-foreground">Loading log…</p>
                  </>
                ) : (
                  <LogView key={detail.data.id} log={detail.data.log} />
                )}
              </section>
            </SheetBody>
          </>
        )}
      </SheetContent>
    </Sheet>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-[11px] text-muted-foreground">{label}</dt>
      <dd className="mt-1">{children}</dd>
    </div>
  );
}

function Time({ iso }: { iso: string | null }) {
  if (!iso) return <span className="text-muted-foreground">—</span>;
  return (
    <time dateTime={iso} className="block">
      <span className="block tabular-nums">{formatTime(iso)}</span>
      <span className="block text-[11px] text-muted-foreground">{timeAgo(iso)}</span>
    </time>
  );
}

function CopyButton({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // Clipboard unavailable (non-secure context): the text is still selectable.
    }
  }
  return (
    <Button type="button" size="sm" variant="ghost" className="h-7 shrink-0 text-[12px] tap-target" onClick={() => void copy()} aria-label={label}>
      {copied ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}
      {copied ? "Copied" : "Copy"}
    </Button>
  );
}

function LogView({ log }: { log: string }) {
  const ref = useRef<HTMLDivElement>(null);
  const lines = useMemo(() => (log ? log.replace(/\n$/, "").split("\n") : []), [log]);
  const errorCount = useMemo(() => lines.filter(isErrorLine).length, [lines]);
  // Newest lines are what matter: land on the bottom, and stay there as it grows.
  useEffect(() => {
    if (ref.current) ref.current.scrollTop = ref.current.scrollHeight;
  }, [log]);

  function jumpToError() {
    ref.current?.querySelector("[data-error]")?.scrollIntoView({ block: "center" });
  }

  return (
    <>
      <div className="flex min-h-7 flex-wrap items-center gap-x-2 gap-y-1">
        <h3 className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">Log</h3>
        {lines.length > 0 && <span className="text-[11px] tabular-nums text-muted-foreground">{lines.length} lines</span>}
        {errorCount > 0 && (
          <button type="button" onClick={jumpToError} className="tap-target inline-flex items-center gap-1 rounded-full bg-red-500/10 px-2 py-0.5 text-[11px] font-medium text-red-700 hover:bg-red-500/20 dark:text-red-300">
            <TriangleAlert className="size-3" aria-hidden />
            {errorCount} {errorCount === 1 ? "error line" : "error lines"}
          </button>
        )}
        {lines.length > 0 && (
          <div className="ml-auto flex items-center">
            <Button type="button" size="sm" variant="ghost" className="h-7 text-[12px] tap-target" onClick={() => ref.current?.scrollTo({ top: ref.current.scrollHeight })}>
              <ArrowDownToLine className="size-3.5" />Bottom
            </Button>
            <CopyButton text={log} label="Copy log" />
          </div>
        )}
      </div>
      {lines.length === 0 ? (
        <p className="rounded-md border border-dashed px-3 py-6 text-center text-[13px] text-muted-foreground">No log was sent for this step.</p>
      ) : (
        <div ref={ref} role="log" aria-label="Step log" tabIndex={0} className="min-h-0 flex-1 overflow-auto rounded-md border bg-muted/40 py-2 font-mono text-[12px] leading-5 focus-visible:outline-2 focus-visible:outline-ring">
          {lines.map((line, index) => {
            const error = isErrorLine(line);
            return (
              <div
                key={index}
                data-error={error || undefined}
                className={cn("flex border-l-2 border-transparent pr-3", error && "border-red-500 bg-red-500/10 text-red-700 dark:text-red-300")}
              >
                <span aria-hidden className="w-11 shrink-0 pr-3 text-right text-muted-foreground/60 tabular-nums select-none">{index + 1}</span>
                <span className="min-w-0 flex-1 whitespace-pre-wrap break-words">{line || " "}</span>
              </div>
            );
          })}
        </div>
      )}
    </>
  );
}
