"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { RefreshCw, Workflow } from "lucide-react";
import { Button } from "@/components/ui/button";
import { apiFetch } from "@/lib/api";
import { automationsKey } from "@/lib/query-keys";
import { STATUS_BADGE, STATUS_LABELS, errorText, formatTime, timeAgo, type Automation } from "@/lib/automations";

export default function AutomationsPage() {
  const query = useQuery({
    queryKey: automationsKey(),
    queryFn: () => apiFetch<{ results: Automation[] }>("/api/automations/"),
    refetchInterval: (q) => (q.state.data?.results.some((a) => a.last_run?.status === "running") ? 15_000 : false),
  });
  const automations = query.data?.results;

  return (
    <div className="flex h-full min-h-0 flex-col">
      <header className="shrink-0 min-h-12 flex flex-wrap items-center gap-x-3 gap-y-1 px-4 max-lg:px-3 py-1.5 border-b border-border/80 bg-background">
        <Workflow className="size-4 text-muted-foreground" />
        <h1 className="text-[13px] font-semibold tracking-tight">Automations</h1>
        <span className="text-[11px] tabular-nums text-muted-foreground">{automations?.length ?? "—"} automations</span>
        <Button className="ml-auto h-7 text-[12px] tap-target" size="sm" variant="ghost" disabled={query.isFetching} onClick={() => void query.refetch()}>
          <RefreshCw className="size-3.5" />Refresh
        </Button>
      </header>
      <main className="min-h-0 flex-1 overflow-y-auto">
        <div className="w-full space-y-2 p-4">
          <p className="text-sm text-muted-foreground">Scripts on the GitHub Actions runner report their runs here as they happen.</p>
          {query.isError && (
            <p role="alert" className="text-sm text-destructive">
              Couldn’t load automations: {errorText(query.error)}. Use Refresh to retry.
            </p>
          )}
          {query.isPending ? (
            <p role="status" className="py-12 text-center text-muted-foreground">Loading automations…</p>
          ) : automations?.length === 0 ? (
            <div className="rounded-lg border border-dashed p-10 text-center">
              <h2 className="font-medium">No automations yet</h2>
              <p className="mt-2 text-sm text-muted-foreground">An automation shows up here the first time it sends an event.</p>
            </div>
          ) : (
            automations?.map((automation) => {
              const run = automation.last_run;
              return (
                <Link
                  key={automation.name}
                  href={`/automations/${automation.name}`}
                  className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border bg-card px-3 py-2 transition-colors hover:bg-accent/40"
                >
                  <h2 className="min-w-0 truncate font-mono text-sm font-semibold">{automation.name}</h2>
                  {run ? (
                    <>
                      <span className="min-w-0 truncate text-xs text-muted-foreground">
                        #{run.number}
                        {run.title && <> · {run.title}</>}
                      </span>
                      <span className={`ml-auto rounded-full px-2 py-0.5 text-xs ${STATUS_BADGE[run.status]}`}>{STATUS_LABELS[run.status]}</span>
                      <span className="w-28 text-right text-xs text-muted-foreground" title={formatTime(run.started_at)}>
                        {timeAgo(run.started_at)}
                      </span>
                    </>
                  ) : (
                    <span className="ml-auto text-xs text-muted-foreground">No runs</span>
                  )}
                </Link>
              );
            })
          )}
        </div>
      </main>
    </div>
  );
}
