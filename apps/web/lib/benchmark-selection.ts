import { subjectKey } from "@/lib/api-benchmark";

export interface CompareChannelOption {
  id: string;
  display_name: string | null;
  platform: string;
  status: string;
  verification_status: string | null;
  verified: boolean;
}

export interface StoredCompareSelection {
  main: string | null;
  competitors: string[];
}

export const LAST_COMPARE_SELECTION_KEY = "sayvors.benchmark.compare.lastSelection";

/** Verified branches lead the picker; API creation order is only a tie-breaker. */
export function sortCompareChannels(channels: CompareChannelOption[]): CompareChannelOption[] {
  return [...channels].sort((a, b) =>
    Number(b.verified) - Number(a.verified)
    || (a.display_name ?? "").localeCompare(b.display_name ?? ""),
  );
}

/** A bare Compare URL must never silently select an unverified branch. */
export function defaultCompareMain(channels: CompareChannelOption[]): string | null {
  const firstVerified = channels.find((channel) => channel.verified);
  return firstVerified ? subjectKey("own", firstVerified.id) : null;
}

export function readLastCompareSelection(): StoredCompareSelection | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(LAST_COMPARE_SELECTION_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as unknown;
    if (!parsed || typeof parsed !== "object") return null;
    const rec = parsed as Record<string, unknown>;
    const main = typeof rec.main === "string" && rec.main ? rec.main : null;
    const competitors = Array.isArray(rec.competitors)
      ? rec.competitors.filter((k): k is string => typeof k === "string" && k.length > 0).slice(0, 5)
      : [];
    if (!main && competitors.length === 0) return null;
    return { main, competitors };
  } catch {
    return null;
  }
}

export function writeLastCompareSelection(sel: StoredCompareSelection): void {
  if (typeof window === "undefined") return;
  try {
    if (!sel.main && sel.competitors.length === 0) return;
    window.localStorage.setItem(LAST_COMPARE_SELECTION_KEY, JSON.stringify({
      main: sel.main,
      competitors: sel.competitors.slice(0, 5),
    }));
  } catch {
    // ignore storage failures
  }
}

/** Keep only keys that still exist in available options; drop duplicates. */
export function sanitizeCompareSelection(
  sel: StoredCompareSelection,
  validKeys: Set<string>,
): StoredCompareSelection {
  const main = sel.main && validKeys.has(sel.main) ? sel.main : null;
  const seen = new Set<string>();
  const competitors: string[] = [];
  for (const k of sel.competitors) {
    if (!validKeys.has(k)) continue;
    if (k === main) continue;
    if (seen.has(k)) continue;
    seen.add(k);
    competitors.push(k);
    if (competitors.length >= 5) break;
  }
  return { main, competitors };
}
