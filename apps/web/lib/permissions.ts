/**
 * Effective workspace permissions for the signed-in principal.
 *
 * `GET /api/v1/team/context` is the only endpoint that tells the client what
 * the current role may do. The shape has one trap: owners are never stored as
 * members, so their `permissions` list is deliberately empty and `is_owner`
 * is the entire answer. Every check here must therefore read
 * `is_owner || permissions.includes(...)`; testing the list alone would hide
 * owner-only affordances from the owner.
 *
 * The response is fetched once per page load and shared, including by
 * concurrent callers that arrive while the request is in flight. Roles change
 * server-side and the server re-checks every request, so a cache that lives
 * no longer than one document is safe.
 */
import { apiFetch } from "@/lib/api-rag";
import type { Dict } from "./i18n/en";

export interface WorkspaceContext {
  is_owner: boolean;
  permissions: string[];
  channel_overrides: Record<string, string>;
  // Present on the full /team/context payload; optional so older callers
  // that only need the permission fields keep type-checking.
  role_name?: string;
  member_id?: string | null;
  business_name?: string | null;
}

let inflight: Promise<WorkspaceContext | null> | null = null;

export function loadWorkspaceContext(): Promise<WorkspaceContext | null> {
  inflight ??= apiFetch("/api/v1/team/context")
    .then((ctx) => ctx as WorkspaceContext)
    .catch(() => {
      // Fail closed: an unknown role must not be shown write-shaped actions.
      // Clearing the cache lets a later render retry instead of pinning the
      // page to "no permissions" after one flaky request.
      inflight = null;
      return null;
    });
  return inflight;
}

/** True when the principal holds `perm`. Owners hold every permission. */
export async function hasPermission(perm: string): Promise<boolean> {
  const ctx = await loadWorkspaceContext();
  return Boolean(ctx && (ctx.is_owner || ctx.permissions?.includes(perm)));
}

/* ── Route-level helpers ────────────────────────────────────────────────
 *
 * The API is the enforcement point (`require_perm`). These helpers only let
 * the interface explain a denial before it happens: which nav item is
 * blocked and why. Unmapped routes are never gated, and an unknown context
 * never hides a page the member can use.
 */

/** Route prefix → the catalog permission the page's primary data needs.
 *  Conservative on purpose: only routes whose backend dependency is clear.
 *  Longest prefix wins. */
export const PATH_PERMISSIONS: Record<string, string> = {
  "/dashboard/benchmark": "benchmark.view",
  "/dashboard/analytics": "analytics.view",
  "/dashboard/locations": "locations.view",
  "/dashboard/guard": "locations.view",
  "/dashboard/reviews": "reviews.view",
  "/dashboard/customer-feedback": "reviews.view",
  "/dashboard/team": "team.view",
};

function normalizePath(pathname: string): string {
  return pathname.length > 1 ? pathname.replace(/\/+$/, "") : pathname;
}

/** The permission that gates `pathname`, or null when the route is ungated. */
export function permissionForPath(pathname: string): string | null {
  const path = normalizePath(pathname);
  let match: { route: string; permission: string } | null = null;
  for (const [route, permission] of Object.entries(PATH_PERMISSIONS)) {
    if (path !== route && !path.startsWith(`${route}/`)) continue;
    if (!match || route.length > match.route.length) match = { route, permission };
  }
  return match?.permission ?? null;
}

/** Synchronous check for render paths that already hold a context.
 *  Fails closed, matching `hasPermission`: unknown is "not allowed". */
export function canAccess(
  ctx: WorkspaceContext | null | undefined,
  permission: string | null,
): boolean {
  if (!permission) return true;
  if (!ctx) return false;
  return Boolean(ctx.is_owner || ctx.permissions?.includes(permission));
}

/** Nav hint for a blocked item, or null when allowed or still unknown. */
export function permissionHint(
  t: Dict,
  ctx: WorkspaceContext | null | undefined,
  permission: string | null,
): string | null {
  if (!permission || !ctx || canAccess(ctx, permission)) return null;
  return t.permissions.navHint;
}
