import type { WorkspaceContext } from "@/lib/permissions";
import { hasGrantedPilotFeature } from "@/lib/pilot-pricing";

/**
 * Dashboard information architecture — single source of truth for the six
 * primary sections + Settings, their tabs, and visibility rules.
 *
 * Navigation is presentation only: backend permissions and approvals remain
 * the enforcement point. While role or entitlement data is still loading we
 * fail open so the UI never flashes a missing section at a paying tenant.
 */
export type DashboardRoleTier = "staff" | "manager" | "owner";

export type DashboardSectionKey =
  | "today"
  | "customers"
  | "branches"
  | "protection"
  | "growth"
  | "reports";

export type DashboardTabKey =
  | "needsDecision"
  | "branchPulse"
  | "inbox"
  | "reviewRequests"
  | "customersLeads"
  | "allBranches"
  | "needsAttention"
  | "alertsCases"
  | "branchChanges"
  | "scanningMonitoring"
  | "info"
  | "performance"
  | "visibility"
  | "content"
  | "monthlyReport"
  | "customReportsExport"
  | "historyScheduling"
  | "accountTeam"
  | "connections"
  | "aiAutomations"
  | "planBilling";

export interface DashboardTab {
  /** URL `tab` query value (camelCase keeps URLs readable and unique). */
  key: DashboardTabKey;
  /** Query values accepted as aliases for legacy bookmarks. */
  aliases?: string[];
  /** Existing plan feature key(s); hidden when the package has none of them. */
  features?: string[];
  /** Optional `view` query value preserved by the shell. */
  view?: string;
  /** Feature keys whose per-account grant shows a "Pilot" badge on this tab. */
  pilotKeys?: string[];
}

export interface DashboardSection {
  key: DashboardSectionKey;
  href: string;
  /** Minimum role tier allowed to see the section. */
  minRole: DashboardRoleTier;
  /** Hide the section when none of these features are enabled. */
  featuresAny?: string[];
  /** Feature keys whose per-account grant shows a "Pilot" badge on this section. */
  pilotKeys?: string[];
  tabs: DashboardTab[];
}

export const DASHBOARD_SECTIONS: DashboardSection[] = [
  {
    key: "today",
    href: "/dashboard",
    minRole: "staff",
    tabs: [
      { key: "branchPulse", aliases: ["branch-pulse"] },
      { key: "needsDecision", aliases: ["needs-decision"] },
    ],
  },
  {
    key: "customers",
    href: "/dashboard/customers",
    minRole: "staff",
    tabs: [
      {
        key: "inbox",
        aliases: [
          "all",
          "google_reviews",
          "customersLeads",
          "customers-leads",
          "contacts",
          "leads",
        ],
        pilotKeys: ["social_inbox"],
      },
    ],
  },
  {
    key: "branches",
    href: "/dashboard/branches",
    minRole: "manager",
    tabs: [
      { key: "allBranches", aliases: ["all"] },
      { key: "needsAttention", aliases: ["needs-attention"] },
    ],
  },
  {
    key: "protection",
    href: "/dashboard/protection",
    minRole: "manager",
    featuresAny: ["guard", "brand_protection"],
    tabs: [
      {
        key: "scanningMonitoring",
        aliases: ["scanning", "monitoring", "brand"],
        features: ["brand_protection"],
      },
      { key: "branchChanges", aliases: ["changes", "branch-changes"], features: ["guard"] },
      { key: "alertsCases", aliases: ["alerts", "cases"], features: ["guard"] },
      { key: "info", aliases: ["overview", "about"] },
    ],
  },
  {
    key: "growth",
    href: "/dashboard/growth",
    minRole: "manager",
    tabs: [
      { key: "performance" },
      { key: "reviewRequests", aliases: ["review-requests"], features: ["review_requests"], pilotKeys: ["review_requests"] },
      { key: "visibility", features: ["benchmarking"], pilotKeys: ["benchmarking", "growth"] },
      { key: "content", features: ["posts", "media", "integrations_api"], pilotKeys: ["integrations_api"] },
    ],
  },
  {
    key: "reports",
    href: "/dashboard/reports",
    minRole: "manager",
    featuresAny: ["reports"],
    pilotKeys: ["reports"],
    tabs: [
      { key: "monthlyReport", aliases: ["monthly"] },
      { key: "customReportsExport", aliases: ["custom", "export"] },
      { key: "historyScheduling", aliases: ["history", "scheduling"] },
    ],
  },
];

export const SETTINGS_TABS: DashboardTab[] = [
  { key: "accountTeam", aliases: ["account", "account-team"] },
  { key: "connections" },
  { key: "aiAutomations", aliases: ["automations", "ai-automations"] },
  { key: "planBilling", aliases: ["plan-billing", "billing", "plans", "usage"] },
];

const ROLE_RANK: Record<DashboardRoleTier, number> = {
  staff: 0,
  manager: 1,
  owner: 2,
};

/**
 * Map the workspace role to the three IA tiers.
 *
 * Unknown context fails open to owner for presentation only — the API still
 * enforces permissions on every request.
 */
export function dashboardRoleTier(ctx?: WorkspaceContext | null): DashboardRoleTier {
  if (!ctx) return "owner";
  if (ctx.is_owner) return "owner";
  const role = String(ctx.role_name || "").toLowerCase();
  const perms = ctx.permissions || [];
  if (
    role.includes("owner") ||
    role.includes("admin") ||
    perms.includes("team.manage") ||
    perms.includes("billing.manage")
  ) {
    return "owner";
  }
  if (
    role.includes("manager") ||
    perms.includes("locations.manage") ||
    perms.includes("benchmark.manage") ||
    perms.includes("posts.publish")
  ) {
    return "manager";
  }
  return "staff";
}

export function roleAtLeast(tier: DashboardRoleTier, min: DashboardRoleTier): boolean {
  return ROLE_RANK[tier] >= ROLE_RANK[min];
}

/** True while entitlements are unknown or the feature is enabled. */
export function featureAllowed(
  features: Record<string, boolean> | undefined | null,
  featuresAny?: string[],
): boolean {
  if (!featuresAny || featuresAny.length === 0) return true;
  if (!features) return true;
  return featuresAny.some((key) => features[key] === true);
}

export function isSectionVisible(
  section: DashboardSection,
  tier: DashboardRoleTier,
  features?: Record<string, boolean> | null,
): boolean {
  if (!roleAtLeast(tier, section.minRole)) return false;
  return featureAllowed(features, section.featuresAny);
}

export function visibleDashboardSections(
  tier: DashboardRoleTier,
  features?: Record<string, boolean> | null,
): DashboardSection[] {
  return DASHBOARD_SECTIONS.filter((section) =>
    isSectionVisible(section, tier, features),
  );
}

export function isTabVisible(
  tab: DashboardTab,
  features?: Record<string, boolean> | null,
): boolean {
  return featureAllowed(features, tab.features);
}

export function visibleTabsFor(
  section: DashboardSection,
  features?: Record<string, boolean> | null,
): DashboardTab[] {
  return section.tabs.filter((tab) => isTabVisible(tab, features));
}

export function sectionByKey(key: DashboardSectionKey): DashboardSection {
  return DASHBOARD_SECTIONS.find((section) => section.key === key)!;
}

/** Resolve a `tab` query value (including legacy aliases) to a known key. */
export function resolveTab<T extends { key: string; aliases?: string[] }>(
  tabs: readonly T[],
  raw: string | null | undefined,
  fallback: T["key"],
): T["key"] {
  if (!raw) return fallback;
  const value = raw.trim();
  const match = tabs.find(
    (tab) =>
      tab.key === value ||
      (tab.aliases || []).some((alias) => alias === value),
  );
  return match ? match.key : fallback;
}

/** Build a section href with a given tab and optional extra query params. */
export function sectionHref(
  href: string,
  tab?: string,
  extra?: Record<string, string | null | undefined>,
): string {
  const params = new URLSearchParams();
  if (tab) params.set("tab", tab);
  for (const [key, value] of Object.entries(extra || {})) {
    if (value != null && value !== "") params.set(key, value);
  }
  const query = params.toString();
  return query ? `${href}?${query}` : href;
}

/** Map an old or new pathname to the section that owns it (for active state). */
export function sectionForPath(pathname: string): DashboardSectionKey | null {
  const path = pathname.replace(/\/+$/, "") || "/dashboard";
  if (path === "/dashboard") return "today";
  // Legacy issue pages are merged into the Tickets queue in Customers; check
  // before the broader `/dashboard/reviews` prefix that remains a Customers
  // inbox view.
  if (
    path.startsWith("/dashboard/reviews/issues") ||
    path.startsWith("/dashboard/issues")
  ) {
    return "customers";
  }
  if (
    path.startsWith("/dashboard/customers") ||
    path.startsWith("/dashboard/reviews") ||
    path.startsWith("/dashboard/customer-feedback") ||
    path.startsWith("/dashboard/tickets") ||
    path.startsWith("/dashboard/approvals") ||
    path.startsWith("/dashboard/outbox") ||
    path.startsWith("/dashboard/leads") ||
    path.startsWith("/dashboard/channels/inbox") ||
    path.startsWith("/dashboard/inbox")
  ) {
    return "customers";
  }
  if (path.startsWith("/dashboard/branches") || path.startsWith("/dashboard/locations")) {
    return "branches";
  }
  if (
    path.startsWith("/dashboard/protection") ||
    path.startsWith("/dashboard/guard") ||
    path.startsWith("/dashboard/verification")
  ) {
    return "protection";
  }
  if (
    path.startsWith("/dashboard/growth") ||
    path.startsWith("/dashboard/analytics") ||
    path.startsWith("/dashboard/benchmark") ||
    path.startsWith("/dashboard/local-rank") ||
    path.startsWith("/dashboard/posts-media") ||
    path.startsWith("/dashboard/posts") ||
    path.startsWith("/dashboard/media") ||
    path.startsWith("/dashboard/channels/foodics")
  ) {
    return "growth";
  }
  if (path.startsWith("/dashboard/reports")) {
    return "reports";
  }
  if (
    path.startsWith("/dashboard/settings") ||
    path.startsWith("/dashboard/profile") ||
    path.startsWith("/dashboard/team") ||
    path.startsWith("/dashboard/automations") ||
    path.startsWith("/dashboard/memory") ||
    path.startsWith("/dashboard/databank") ||
    path.startsWith("/dashboard/business-intake") ||
    path.startsWith("/dashboard/billing") ||
    path.startsWith("/dashboard/plans") ||
    path.startsWith("/dashboard/usage") ||
    path.startsWith("/dashboard/channels")
  ) {
    // Channel hubs are connection surfaces now.
    return null;
  }
  return null;
}
