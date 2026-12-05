"use client";

import { useQuery } from "@tanstack/react-query";

import { loadWorkspaceContext, type WorkspaceContext } from "./permissions";
import { queryKeys } from "./query-keys";

/** The signed-in member's workspace context (role, permissions, owner flag).
 *
 * One shared cache entry for the sidebar, the page gate and the team page.
 * The queryFn goes through `loadWorkspaceContext`, so it also shares the
 * in-flight promise with older `hasPermission` callers — one network request
 * per document, whichever path asks first. The context is intentionally
 * per-document: the server re-checks every request, so a role change applies
 * on the next page load, not mid-render.
 */
export function useTeamContext(enabled = true) {
  return useQuery<WorkspaceContext>({
    queryKey: queryKeys.team.context(),
    queryFn: async () => {
      const ctx = await loadWorkspaceContext();
      // loadWorkspaceContext swallows the error to keep legacy callers
      // fail-closed; surface it so TanStack can retry on a later mount
      // instead of caching "no access" for the whole document.
      if (!ctx) throw new Error("Workspace context unavailable");
      return ctx;
    },
    enabled,
    retry: false,
    staleTime: 5 * 60_000,
  });
}
