/** Centralized TanStack Query keys so invalidation is consistent. */

export const meKey = () => ["me"] as const;

export const projectsKey = () => ["projects"] as const;
export const projectKey = (projectId: number) => ["project", projectId] as const;
export const projectRepositoriesKey = (projectId: number) => ["project-repositories", projectId] as const;
export const githubRepositoriesKey = () => ["github-repositories"] as const;

export const taskListKey = (projectId: number, viewId?: number | null) =>
  ["tasks", projectId, viewId ?? null] as const;

/** Key for the infinite, server-paginated task query used by the board/list.
 *  Filters are stringified so object-identity doesn't invalidate the cache on
 *  every re-render of the board page. */
export const taskInfiniteKey = (args: {
  projectId: number | null;
  columnId: number | null;
  columnName: string | null;
  columnKind?: string | null;
  filtersKey: string;
}) =>
  [
    "tasks-infinite",
    args.projectId,
    args.columnId,
    args.columnName,
    args.filtersKey,
    args.columnKind ?? null,
  ] as const;

export const taskKey = (key: string) => ["task", key] as const;

export const taskCommentsKey = (key: string) => ["task-comments", key] as const;

/** Cross-project "my open tasks" (dashboard inbox). Lives under the
 *  ["tasks"] namespace so existing mutation/WS invalidations refresh it. */
export const myTasksKey = () => ["tasks", "mine"] as const;

/** Cross-project "to review" page (reviewer=me). Lives under the ["tasks"]
 *  namespace so existing mutation/WS invalidations refresh it. */
export const toReviewKey = () => ["tasks", "to-review"] as const;

/** Cross-project unclaimed reviews (reviewer=none in review-kind columns).
 *  Lives under ["tasks"] so mutation invalidations refresh it. */
export const unclaimedReviewsKey = () => ["tasks", "unclaimed-reviews"] as const;

/** Everything sitting in a review-kind column across all projects, whoever
 *  the reviewer is — backs the "In review with others" section on the To
 *  Review page. Lives under ["tasks"] so mutation invalidations refresh it. */
export const allInReviewKey = () => ["tasks", "all-in-review"] as const;

export const viewsKey = () => ["views"] as const;

export const usersKey = () => ["users"] as const;

export const recurringKey = (projectId: number) =>
  ["recurring", projectId] as const;

export const focusKey = () => ["focus"] as const;

// Bets (Cyt OS) — everything under ["bets"] so bet.* WS events / mutations
// can invalidate the whole namespace at once. `projectId` is a project id,
// `"all"` for the cross-project view, or `null` when the query is disabled.
export const betsKey = (projectId: number | "all" | null, period: string) =>
  ["bets", projectId, period] as const;

// Wiki — hierarchical docs (workspace-global). Everything lives under the
// ["wiki"] namespace so the tree socket can invalidate it all at once.
export const wikiTreeKey = (filtersKey = "") =>
  ["wiki", "tree", filtersKey] as const;
export const wikiDocKey = (key: string) => ["wiki", "doc", key] as const;

// Drive — B2 object browser (no realtime; mutations invalidate ["drive"]).
export const driveListKey = (prefix = "") => ["drive", "list", prefix] as const;

// Reports — bot-written HTML pages (agents publish over MCP; humans read).
export const reportsListKey = (search = "") => ["reports", "list", search] as const;
export const reportKey = (key: string) => ["reports", "detail", key] as const;

// LLM Wiki — read-only markdown pages in B2 (llm-wiki/ prefix); agents write.
export const llmWikiListKey = () => ["llm-wiki", "list"] as const;
export const llmWikiPageKey = (slug: string) =>
  ["llm-wiki", "page", slug] as const;
export const llmWikiGraphKey = () => ["llm-wiki", "graph"] as const;

// Meetings — recordings pushed in by the pipeline (workspace-global).
// Everything lives under ["meetings"] so the meetings socket can invalidate
// the list, graph, facets and any open detail at once.
export const meetingsListKey = (filtersKey = "") =>
  ["meetings", "list", filtersKey] as const;
export const meetingsGraphKey = (filtersKey = "") =>
  ["meetings", "graph", filtersKey] as const;
export const meetingsFacetsKey = () => ["meetings", "facets"] as const;
export const meetingEntitiesKey = () => ["meetings", "entities"] as const;
export const meetingKey = (key: string) => ["meetings", "detail", key] as const;
export const meetingRelatedKey = (key: string) =>
  ["meetings", "related", key] as const;

// Notifications — per-user inbox. The list query's response also carries
// `unread_count`, so `notificationsUnreadKey` is only used by the
// standalone `/api/notifications/unread_count/` poll (WS fallback).
export const notificationsKey = () => ["notifications", "list"] as const;
export const notificationsUnreadKey = () =>
  ["notifications", "unread-count"] as const;

// Outbound webhooks — per-user endpoints. Deliveries live under the same
// ["webhooks"] namespace but are fetched lazily per endpoint on expand.
export const webhooksKey = () => ["webhooks"] as const;
export const webhookDeliveriesKey = (endpointId: number) =>
  ["webhooks", endpointId, "deliveries"] as const;

// Analytics. `projectId` null = all projects.
export const throughputKey = (
  projectId: number | null,
  from: string,
  to: string,
  tz: string,
) => ["analytics", "throughput", projectId, from, to, tz] as const;

// `weekStart` is the Monday of the selected week ("current" sentinel when
// following the live current week rather than a pinned date).
export const weeklyCompletionsKey = (
  projectId: number | null,
  weekStart: string,
  weeks: number,
  tz: string,
) => ["analytics", "completions", projectId, weekStart, weeks, tz] as const;

// Inbound event inbox.
export const eventSourcesKey = () => ["event-sources"] as const;
export const externalEventsKey = (filters: {
  source?: number;
  workflow_status?: string;
  search?: string;
}) => ["external-events", "list", filters] as const;
export const externalEventSummaryKey = (source?: number) =>
  ["external-events", "summary", source ?? "all"] as const;

// Workspace-wide external service directory.
export const infrastructureServicesKey = () =>
  ["infrastructure-services"] as const;

// MCP auth. OAuth connections (client apps holding tokens for the current
// user) and personal access tokens for headless MCP clients.
export const oauthConnectionsKey = () => ["oauth-connections"] as const;
export const mcpTokensKey = () => ["mcp-tokens"] as const;

export const githubPullRequestsKey = () => ["github-pull-requests"] as const;

export const routinesKey = () => ["routines"] as const;
export const routineKey = (id: string) => ["routines", id] as const;
export const routineRunsKey = (id: string) => ["routines", id, "runs"] as const;

export const automationsKey = () => ["automations"] as const;
export const automationKey = (name: string) => ["automations", name] as const;
export const automationRunsKey = (name: string, limit: number) => ["automations", name, "runs", limit] as const;
export const automationStepKey = (id: number) => ["automations", "steps", id] as const;
export const automationSubscriptionsKey = () => ["automations", "subscriptions"] as const;

// CRM. Everything lives under ["crm"] so the crm socket (and any write) can
// invalidate the lot — one update moves the lead card, its thread, the
// activity feed and the contact lists at once.
export const crmContactsKey = (filtersKey = "") =>
  ["crm", "contacts", filtersKey] as const;
export const crmContactKey = (id: number) => ["crm", "contact", id] as const;
export const crmLeadsKey = (project = "") => ["crm", "leads", project] as const;
export const crmLeadKey = (key: string) => ["crm", "lead", key] as const;
export const crmActivityKey = (days: number, project = "") =>
  ["crm", "activity", days, project] as const;
export const crmProjectsKey = () => ["crm", "projects"] as const;
export const crmPaymentsKey = (filtersKey = "") => ["crm", "payments", filtersKey] as const;
export const crmLicencesKey = (filtersKey = "") => ["crm", "licences", filtersKey] as const;

/** Settings → Access (staff only): every user's modules and projects. */
export const accessKey = () => ["access"] as const;
