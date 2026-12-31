/**
 * Today dashboard tabs. Branch pulse is the default and first tab; Needs
 * attention (key `needsDecision` for legacy deep links) is the second tab.
 */
export type TodayTab = "needsDecision" | "branchPulse";

export const TODAY_TABS: TodayTab[] = ["branchPulse", "needsDecision"];

export const DEFAULT_TODAY_TAB: TodayTab = "branchPulse";

/** Resolve `?tab=` (including legacy aliases) to a Today tab, or null. */
export function resolveTodayTab(raw: string | null | undefined): TodayTab | null {
  if (raw === "branchPulse" || raw === "branch-pulse") return "branchPulse";
  if (raw === "needsDecision" || raw === "needs-decision") return "needsDecision";
  return null;
}
