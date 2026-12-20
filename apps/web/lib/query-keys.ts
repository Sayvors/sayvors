/**
 * Centralised query keys.
 *
 * One factory per domain. Keys are arrays so TanStack can prefix-match for
 * invalidation (e.g. invalidateKeys(["channels"]) drops every channel query).
 *
 * Rule of thumb: a key is derived only from its inputs — never from component
 * state — so two components asking for the same thing share one cache entry.
 */
export const queryKeys = {
  channels: {
    all: () => ["channels"] as const,
    list: (limit = 100) => ["channels", "list", limit] as const,
    autoreply: (channelId: string) => ["channels", "autoreply", channelId] as const,
    services: (channelId: string) => ["channels", "services", channelId] as const,
    reviews: (channelId: string, status: string, limit: number) =>
      ["channels", "reviews", channelId, status, limit] as const,
  },
  meta: {
    connections: () => ["meta", "connections"] as const,
    assets: (provider: string) => ["meta", "assets", provider] as const,
  },
  reviews: {
    all: () => ["reviews"] as const,
    latest: (limit: number) => ["reviews", "latest", limit] as const,
  },
  reviewIssues: {
    all: () => ["review-issues"] as const,
    list: (status: string, ticketed: boolean, limit: number) =>
      ["review-issues", "list", status, ticketed, limit] as const,
  },
  issues: {
    all: () => ["issues"] as const,
    channels: () => ["issues", "channels"] as const,
    list: (channelId: string) => ["issues", "list", channelId || "all"] as const,
  },
  databank: {
    all: () => ["databank"] as const,
  },
  services: {
    all: () => ["services"] as const,
    channels: () => ["services", "channels"] as const,
    list: (scope: string, groupKey = "") => ["services", "list", scope, groupKey] as const,
  },
  insights: {
    all: (days: number, channelId: string | null) => ["insights", days, channelId ?? "all"] as const,
  },
  usage: {
    summary: (days: number) => ["usage", "summary", days] as const,
    whatsapp: (days: number) => ["usage", "whatsapp", days] as const,
  },
  verification: {
    channels: () => ["verification", "channels"] as const,
    detail: (channelId: string) => ["verification", "detail", channelId] as const,
  },
  notifications: {
    all: () => ["notifications"] as const,
    list: (filter: string, category: string) =>
      ["notifications", "list", filter, category] as const,
    categories: () => ["notifications", "categories"] as const,
    settings: () => ["notifications", "settings"] as const,
  },
  analytics: {
    channels: () => ["analytics", "channels"] as const,
    overview: (days: number, channelId: string | null) =>
      ["analytics", "overview", days, channelId ?? "all"] as const,
    pulse: (days: number, channelId: string | null) =>
      ["analytics", "pulse", days, channelId ?? "all"] as const,
    presence: (channelId: string | null) => ["analytics", "presence", channelId ?? "all"] as const,
    ratingMovement: (months: number, channelId: string | null) =>
      ["analytics", "rating-movement", months, channelId ?? "all"] as const,
    guardDaily: (days: number, channelId: string | null) =>
      ["analytics", "guard-daily", days, channelId ?? "all"] as const,
  },
  growth: {
    all: (days: number, channelId: string | null) => ["growth", days, channelId ?? "all"] as const,
  },
  customers: {
    list: (search: string, platform: string, category: string, priority: string, important: boolean, sort: string) =>
      ["customers", "list", search, platform, category, priority, important, sort] as const,
    profile: (channelId: string, key: string) => ["customers", "profile", channelId, key] as const,
  },
  leads: {
    all: () => ["leads"] as const,
    list: (platform: string | undefined, priorityFirst: boolean) =>
      ["leads", "list", platform ?? "all", priorityFirst] as const,
  },
  billing: {
    all: () => ["billing"] as const,
    plans: () => ["billing", "plans"] as const,
    entitlements: () => ["billing", "entitlements"] as const,
    budget: () => ["billing", "budget"] as const,
    account: () => ["billing", "account"] as const,
    profile: () => ["billing", "profile"] as const,
    paymentMethods: () => ["billing", "payment-methods"] as const,
  },
  team: {
    all: () => ["team"] as const,
    members: () => ["team", "members"] as const,
    roles: () => ["team", "roles"] as const,
    context: () => ["team", "context"] as const,
    channels: () => ["team", "channels"] as const,
    permissions: () => ["team", "permissions"] as const,
  },
  settings: {
    all: () => ["settings", "all"] as const,
    metaConnections: () => ["settings", "meta-connections"] as const,
    deletion: () => ["settings", "deletion"] as const,
  },
  memory: {
    all: () => ["memory"] as const,
    list: (status: string) => ["memory", "list", status] as const,
    settings: () => ["memory", "settings"] as const,
  },
  posts: {
    publishJobs: (limit = 50) => ["posts", "publish-jobs", limit] as const,
    publishTargets: () => ["posts", "publish-targets"] as const,
  },
  outbox: {
    all: () => ["outbox"] as const,
    channels: () => ["outbox", "channels"] as const,
    scope: (scope: string | null, ids: string[]) =>
      ["outbox", "scope", scope ?? "all", [...ids].sort().join(",")] as const,
  },
  google: {
    channels: () => ["google", "channels"] as const,
    media: (channelIds: string[], category: string) =>
      ["google", "media", [...channelIds].sort().join(","), category || "all"] as const,
  },
  benchmark: {
    reviewThemes: (keys: string[]) => ["benchmark", "review-themes", keys.join("|")] as const,
  },
  aiVisibility: {
    all: () => ["ai-visibility"] as const,
    overview: (channelId: string, days: number) => ["ai-visibility", "overview", channelId, days] as const,
    prompts: (channelId: string, archived: boolean) => ["ai-visibility", "prompts", channelId, archived] as const,
    runs: (channelId: string, status: string, promptId: string, limit: number, offset: number) =>
      ["ai-visibility", "runs", channelId, status, promptId, limit, offset] as const,
    detail: (runId: string) => ["ai-visibility", "run", runId] as const,
    latestQuerySet: (channelId: string) => ["ai-visibility", "query-set", "latest", channelId] as const,
  },
};
