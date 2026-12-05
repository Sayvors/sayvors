"use client";

/* Global RBAC-denial bus.
 *
 * apiFetch dispatches here when the API answers 403 with a plain
 * "Missing permission: <perm>" detail (the team-role gate, not a plan
 * entitlement). PermissionPrompt subscribes and explains it in the user's
 * language; the thrown error stays friendly instead of echoing backend
 * wording into a form.
 */

export interface PermissionDeniedDetail {
  /** Catalog permission the role lacked, e.g. "benchmark.view". */
  permission: string | null;
}

const EVENT_NAME = "sayvors:permission-denied";

export function notifyPermissionDenied(detail: PermissionDeniedDetail): void {
  if (typeof window === "undefined") return;
  window.dispatchEvent(new CustomEvent<PermissionDeniedDetail>(EVENT_NAME, { detail }));
}

export function subscribePermissionDenied(
  handler: (detail: PermissionDeniedDetail) => void,
): () => void {
  const listener = (e: Event) => {
    handler((e as CustomEvent<PermissionDeniedDetail>).detail);
  };
  window.addEventListener(EVENT_NAME, listener);
  return () => window.removeEventListener(EVENT_NAME, listener);
}
