"use client";

/**
 * Settings → Notifications. One section for now: Automations. Everyone who can
 * open Automations gets a notification (bell + push) when a run starts or
 * fails, for every automation, unless they turn that automation off here.
 * Backend: `AutomationSubscriptionView` (`/api/automations/subscriptions/`).
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { apiFetch } from "@/lib/api";
import { errorText, timeAgo } from "@/lib/automations";
import { automationSubscriptionsKey } from "@/lib/query-keys";

type Subscription = { name: string; last_event_at: string | null; subscribed: boolean };

const SUBSCRIPTIONS_URL = "/api/automations/subscriptions/";

export default function NotificationSettingsPage() {
  const queryClient = useQueryClient();
  const subscriptions = useQuery({
    queryKey: automationSubscriptionsKey(),
    queryFn: () => apiFetch<Subscription[]>(SUBSCRIPTIONS_URL),
  });
  const toggle = useMutation({
    mutationFn: ({ name, subscribed }: { name: string; subscribed: boolean }) =>
      apiFetch<Subscription>(`${SUBSCRIPTIONS_URL}${encodeURIComponent(name)}/`, { method: "PUT", body: { subscribed } }),
    onMutate: ({ name, subscribed }) => {
      queryClient.setQueryData<Subscription[]>(automationSubscriptionsKey(), (rows) =>
        rows?.map((row) => (row.name === name ? { ...row, subscribed } : row)),
      );
    },
    onError: (error, { name }) => toast.error(`Couldn’t change ${name}: ${errorText(error)}`),
    onSettled: () => queryClient.invalidateQueries({ queryKey: automationSubscriptionsKey() }),
  });

  return (
    <div className="h-full min-h-0 overflow-y-auto">
      <div className="px-8 max-lg:px-4 py-8 max-lg:py-5 max-w-2xl space-y-8">
        <header>
          <h1 className="text-[20px] font-semibold tracking-tight">Notifications</h1>
          <p className="mt-1 text-[13px] text-muted-foreground">
            What lands in your inbox and, with push on, on your phone or desktop.
          </p>
        </header>

        <section>
          <h2 className="text-[15px] font-semibold">Automations</h2>
          <p className="mt-0.5 text-[13px] text-muted-foreground">
            A notification when a run starts, and when it fails or stops reporting. Nothing when it passes.
          </p>
          <div className="mt-3">
            {subscriptions.isPending ? (
              <div role="status" aria-label="Loading automations" className="grid place-items-center py-10">
                <div className="size-4 rounded-full border-2 border-muted-foreground/30 border-t-foreground animate-spin" />
              </div>
            ) : subscriptions.isError ? (
              <p role="alert" className="text-[13px] text-destructive">
                Couldn’t load automations: {errorText(subscriptions.error)}.
                <Button variant="link" size="sm" disabled={subscriptions.isFetching} onClick={() => void subscriptions.refetch()}>
                  Retry
                </Button>
              </p>
            ) : subscriptions.data.length === 0 ? (
              <p className="rounded-lg border border-dashed px-4 py-6 text-center text-[13px] text-muted-foreground">
                No automations have reported yet. Each one appears here after its first run, turned on.
              </p>
            ) : (
              <ul className="divide-y divide-border rounded-lg border border-border">
                {subscriptions.data.map((row) => (
                  <li key={row.name}>
                    <label className="flex cursor-pointer items-center gap-4 px-4 py-3">
                      <span className="min-w-0 flex-1">
                        <span className="block truncate font-mono text-[13px] font-medium">{row.name}</span>
                        <span className="block text-[12px] text-muted-foreground">
                          {row.last_event_at ? `Last reported ${timeAgo(row.last_event_at)}` : "Never reported"}
                        </span>
                      </span>
                      <Switch
                        checked={row.subscribed}
                        aria-label={`Notify me about ${row.name}`}
                        onCheckedChange={(subscribed) => toggle.mutate({ name: row.name, subscribed })}
                      />
                    </label>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
