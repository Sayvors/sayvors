/**
 * Legacy dashboard route → new IA destination redirects.
 *
 * Pure function so middleware stays thin and the mapping is unit-tested.
 * Query params that are not part of the old route contract are preserved;
 * legacy `tab` values are translated to the new section tab + view/filter.
 */

const LOCATION_PROFILE_SECTIONS = new Set([
  "details",
  "categories",
  "hours",
  "special-hours",
  "more-hours",
  "service-area",
  "attributes",
  "description",
  "services",
]);

const POSTS_TABS = new Set(["posts", "google", "recommend"]);
const CHANNEL_SLUGS = new Set(["whatsapp", "instagram", "facebook", "x", "foodics"]);

function build(
  pathname: string,
  params: URLSearchParams,
  extra?: Record<string, string | undefined>,
): string {
  const next = new URLSearchParams(params);
  for (const [key, value] of Object.entries(extra || {})) {
    if (value == null || value === "") next.delete(key);
    else next.set(key, value);
  }
  const query = next.toString();
  return query ? `${pathname}?${query}` : pathname;
}

function withoutTab(params: URLSearchParams): { tab: string | null; rest: URLSearchParams } {
  const rest = new URLSearchParams(params);
  const tab = rest.get("tab");
  rest.delete("tab");
  return { tab, rest };
}

function settingsRedirect(
  params: URLSearchParams,
  extra: Record<string, string | undefined>,
): string {
  return build("/dashboard/settings", params, {
    tab: "accountTeam",
    ...extra,
  });
}

/**
 * Return the new URL for an old `/dashboard/*` path, or null when the path is
 * already in the new IA (or unrelated).
 */
export function dashboardRedirect(pathname: string, search = ""): string | null {
  const path = pathname.length > 1 ? pathname.replace(/\/+$/, "") : pathname;
  const params = new URLSearchParams(search.startsWith("?") ? search.slice(1) : search);

  // ── Today / root ────────────────────────────────────────────────────────
  if (path === "/dashboard" || path === "/dashboard/") return null;

  // ── Customers ───────────────────────────────────────────────────────────
  if (path === "/dashboard/inbox" || path === "/dashboard/channels/inbox") {
    return build("/dashboard/customers", params, { tab: "inbox" });
  }
  if (path === "/dashboard/reviews") {
    const { tab, rest } = withoutTab(params);
    return build("/dashboard/customers", rest, {
      tab: "inbox",
      view: "reviews",
      reviews_tab: tab ?? undefined,
    });
  }
  if (path === "/dashboard/reviews/issues" || path === "/dashboard/issues") {
    return build("/dashboard/reports", params, {
      tab: "monthlyReport",
      section: "review-topics",
    });
  }
  if (path === "/dashboard/reviews/playground") {
    return settingsRedirect(params, {
      tab: "aiAutomations",
      view: "playground",
    });
  }
  if (path === "/dashboard/customer-feedback") {
    return build("/dashboard/customers", params, {
      tab: "inbox",
      view: "customer-feedback",
    });
  }
  if (path === "/dashboard/tickets") {
    const { tab, rest } = withoutTab(params);
    return build("/dashboard/customers", rest, {
      tab: "inbox",
      view: "tickets",
      ticket_status: tab ?? undefined,
    });
  }
  if (path === "/dashboard/approvals") {
    const { tab, rest } = withoutTab(params);
    return build("/dashboard/customers", rest, {
      tab: "inbox",
      view: "approvals",
      approval: "needs-approval",
      approval_status: tab ?? undefined,
    });
  }
  if (path === "/dashboard/outbox") {
    const { tab, rest } = withoutTab(params);
    return build("/dashboard/customers", rest, {
      tab: "inbox",
      view: "outbox",
      outbox_tab: tab ?? undefined,
    });
  }
  if (path === "/dashboard/leads") {
    return build("/dashboard/customers", params, {
      tab: "customersLeads",
      view: "pipeline",
    });
  }
  if (path === "/dashboard/leads-archive") {
    return build("/dashboard/customers", params, {
      tab: "customersLeads",
      view: "pipeline",
      archived: "1",
    });
  }
  if (path === "/dashboard/customers") return null;

  // ── Branches ────────────────────────────────────────────────────────────
  if (path === "/dashboard/locations") {
    const { tab, rest } = withoutTab(params);
    const section = tab && LOCATION_PROFILE_SECTIONS.has(tab) ? tab : undefined;
    return build("/dashboard/branches", rest, {
      tab: "allBranches",
      section,
    });
  }
  if (path === "/dashboard/locations/new") {
    return build("/dashboard/branches/new", params);
  }
  if (path === "/dashboard/locations/new/customize") {
    return build("/dashboard/branches/new/customize", params);
  }
  if (path === "/dashboard/services") {
    return build("/dashboard/branches", params, {
      tab: "allBranches",
      view: "services",
    });
  }
  if (path === "/dashboard/branches" || path.startsWith("/dashboard/branches/")) {
    return null;
  }

  // ── Protection ──────────────────────────────────────────────────────────
  if (path === "/dashboard/guard") {
    const { tab, rest } = withoutTab(params);
    return build("/dashboard/protection", rest, {
      tab: tab === "brand" ? "scanningMonitoring" : "alertsCases",
      view: tab === "brand" ? "brand" : undefined,
    });
  }
  const guardLocation = path.match(/^\/dashboard\/guard\/locations\/([^/]+)$/);
  if (guardLocation) {
    return build("/dashboard/protection", params, {
      tab: "branchChanges",
      branch: decodeURIComponent(guardLocation[1]),
    });
  }
  const guardScan = path.match(/^\/dashboard\/guard\/scans\/([^/]+)$/);
  if (guardScan) {
    return build("/dashboard/protection", params, {
      tab: "scanningMonitoring",
      scan: decodeURIComponent(guardScan[1]),
    });
  }
  const guardReport = path.match(/^\/dashboard\/guard\/alerts\/([^/]+)\/report-guide$/);
  if (guardReport) {
    return build("/dashboard/protection", params, {
      tab: "alertsCases",
      alert: decodeURIComponent(guardReport[1]),
      view: "report-guide",
    });
  }
  if (path === "/dashboard/verification") {
    return settingsRedirect(params, { tab: "connections", view: "verification" });
  }
  if (path === "/dashboard/protection" || path.startsWith("/dashboard/protection/")) {
    return null;
  }

  // ── Growth ──────────────────────────────────────────────────────────────
  if (path === "/dashboard/analytics") {
    const { tab, rest } = withoutTab(params);
    if (tab === "staff") {
      return build("/dashboard/reports", rest, {
        tab: "monthlyReport",
        section: "employee-mentions",
      });
    }
    const view = tab === "insights" || tab === "growth" ? tab : "overview";
    return build("/dashboard/growth", rest, {
      tab: "performance",
      view,
    });
  }
  const staffProfile = path.match(/^\/dashboard\/analytics\/staff\/([^/]+)$/);
  if (staffProfile) {
    return build("/dashboard/reports", params, {
      tab: "monthlyReport",
      section: "employee-mentions",
      staff: decodeURIComponent(staffProfile[1]),
    });
  }
  if (path === "/dashboard/benchmark") {
    return build("/dashboard/growth", params, {
      tab: "visibility",
      view: "benchmark",
    });
  }
  if (path === "/dashboard/benchmark/compare") {
    return build("/dashboard/growth", params, {
      tab: "visibility",
      view: "compare",
    });
  }
  const benchmarkDetail = path.match(/^\/dashboard\/benchmark\/([^/]+)$/);
  if (benchmarkDetail) {
    const id = decodeURIComponent(benchmarkDetail[1]);
    return build("/dashboard/growth", params, {
      tab: "visibility",
      view: "compare",
      main: `saved:${id}`,
    });
  }
  if (path === "/dashboard/local-rank") {
    return build("/dashboard/growth", params, {
      tab: "visibility",
      view: "rank-grid",
    });
  }
  if (path === "/dashboard/ai-visibility") {
    return build("/dashboard/growth", params, {
      tab: "visibility",
    });
  }
  if (path === "/dashboard/posts-media") {
    const { tab, rest } = withoutTab(params);
    const view = tab && POSTS_TABS.has(tab) ? tab : "posts";
    return build("/dashboard/growth", rest, {
      tab: "content",
      view,
    });
  }
  if (
    path === "/dashboard/posts" ||
    path === "/dashboard/media" ||
    path === "/dashboard/channels/publish"
  ) {
    return build("/dashboard/growth", params, {
      tab: "content",
      view: "posts",
    });
  }
  if (path === "/dashboard/growth" || path.startsWith("/dashboard/growth/")) {
    return null;
  }

  // ── Reports ─────────────────────────────────────────────────────────────
  if (path === "/dashboard/reports" || path.startsWith("/dashboard/reports/")) {
    return null;
  }

  // ── Settings / account / billing ────────────────────────────────────────
  if (path === "/dashboard/settings") {
    const { tab, rest } = withoutTab(params);
    if (!tab) return null;
    if (tab === "account") {
      return build("/dashboard/settings", rest, { tab: "accountTeam" });
    }
    if (tab === "google" || tab === "social" || tab === "connections") {
      return build("/dashboard/settings", rest, {
        tab: "connections",
        view: tab === "connections" ? "api" : tab,
      });
    }
    if (tab === "leads") {
      return build("/dashboard/settings", rest, {
        tab: "aiAutomations",
        view: "lead-automation",
      });
    }
    // Already a new tab (accountTeam/connections/aiAutomations/planBilling).
    return null;
  }
  if (path === "/dashboard/profile") {
    return settingsRedirect(params, { tab: "accountTeam", view: "profile" });
  }
  if (path === "/dashboard/team") {
    return settingsRedirect(params, { tab: "accountTeam", view: "members" });
  }
  if (path === "/dashboard/automations") {
    return settingsRedirect(params, { tab: "aiAutomations" });
  }
  if (path === "/dashboard/memory") {
    return settingsRedirect(params, { tab: "aiAutomations", view: "memory" });
  }
  if (path === "/dashboard/databank" || path === "/dashboard/databank/new") {
    return settingsRedirect(params, {
      tab: "aiAutomations",
      view: path.endsWith("/new") ? "databank-new" : "databank",
    });
  }
  if (path === "/dashboard/business-intake") {
    return settingsRedirect(params, {
      tab: "aiAutomations",
      view: "business-intake",
    });
  }
  if (path === "/dashboard/templates") {
    return settingsRedirect(params, {
      tab: "connections",
      channel: "whatsapp",
      view: "templates",
    });
  }
  if (path === "/dashboard/catalog") {
    return settingsRedirect(params, {
      tab: "connections",
      channel: "whatsapp",
      view: "catalog",
    });
  }
  if (path === "/dashboard/usage") {
    return settingsRedirect(params, { tab: "planBilling", view: "usage" });
  }
  if (path === "/dashboard/billing") {
    return settingsRedirect(params, { tab: "planBilling", view: "billing" });
  }
  if (path === "/dashboard/billing/credit") {
    return settingsRedirect(params, { tab: "planBilling", view: "credit" });
  }
  if (path === "/dashboard/billing/topup") {
    return settingsRedirect(params, { tab: "planBilling", view: "topup" });
  }
  if (path === "/dashboard/plans") {
    return settingsRedirect(params, { tab: "planBilling", view: "plans" });
  }

  // ── Channels → Settings > Connections (channel hubs preserved) ──────────
  if (path === "/dashboard/channels" || path === "/dashboard/connect") {
    return settingsRedirect(params, { tab: "connections" });
  }
  const channelSub = path.match(/^\/dashboard\/channels\/whatsapp\/(templates|catalog|connect)$/);
  if (channelSub) {
    const view = channelSub[1] === "connect" ? "connect" : channelSub[1];
    return settingsRedirect(params, {
      tab: "connections",
      channel: "whatsapp",
      view,
    });
  }
  const channelSettings = path.match(/^\/dashboard\/channels\/([^/]+)\/settings$/);
  if (channelSettings) {
    const slug = decodeURIComponent(channelSettings[1]);
    if (slug === "whatsapp" || slug === "instagram" || slug === "facebook" || slug === "x" || slug === "foodics") {
      return settingsRedirect(params, {
        tab: "connections",
        channel: slug,
        view: "settings",
      });
    }
    return settingsRedirect(params, { tab: "connections" });
  }
  const channelBase = path.match(/^\/dashboard\/channels\/([^/]+)$/);
  if (channelBase) {
    const slug = decodeURIComponent(channelBase[1]);
    if (CHANNEL_SLUGS.has(slug)) {
      const { tab, rest } = withoutTab(params);
      if (slug === "foodics") {
        // Foodics hub split: analytics in Growth > Performance, menu/products
        // in Growth > Content, branch mapping/connection in Settings.
        if (tab === "overview") {
          return build("/dashboard/growth", rest, {
            tab: "performance",
            view: "foodics",
          });
        }
        if (tab === "products" || tab === "menu") {
          return build("/dashboard/growth", rest, {
            tab: "content",
            view: "foodics",
          });
        }
        return build("/dashboard/settings", rest, {
          tab: "connections",
          channel: "foodics",
          view: tab === "branches" ? "branches" : "settings",
        });
      }
      const view =
        slug === "whatsapp" && tab && ["profile", "numbers", "settings", "catalog", "templates"].includes(tab)
          ? tab
          : tab === "connect"
            ? "connect"
            : undefined;
      return build("/dashboard/settings", rest, {
        tab: "connections",
        channel: slug,
        view,
      });
    }
    // Unknown channel slug — keep old workspace page reachable? Redirect safely.
    return settingsRedirect(params, { tab: "connections" });
  }
  const channelConnect = path.match(/^\/dashboard\/channels\/([^/]+)\/connect$/);
  if (channelConnect) {
    const slug = decodeURIComponent(channelConnect[1]);
    return settingsRedirect(params, {
      tab: "connections",
      channel: CHANNEL_SLUGS.has(slug) ? slug : undefined,
      view: "connect",
    });
  }
  if (path.startsWith("/dashboard/channels/")) {
    return settingsRedirect(params, { tab: "connections" });
  }

  // Unknown legacy dashboard paths fall through to normal Next routing/404.
  return null;
}
