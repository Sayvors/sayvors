/**
 * Fired after a Guard alert is changed (status, whitelist, case, media delete)
 * so the Protection tab bar can refresh its open-alerts dot immediately.
 */
export const GUARD_ALERTS_CHANGED_EVENT = "sayvors:guard-alerts-changed";

export function notifyGuardAlertsChanged(): void {
  if (typeof window === "undefined") return;
  window.dispatchEvent(new Event(GUARD_ALERTS_CHANGED_EVENT));
}
