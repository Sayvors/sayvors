"use client";

import { useQuery } from "@tanstack/react-query";
import { getEntitlements } from "@/lib/api-billing";
import { queryKeys } from "@/lib/query-keys";

/**
 * Whether the current plan includes `feature`.
 * Returns null while entitlements are loading so callers never flash a lock.
 */
export function useFeatureEnabled(feature: string): boolean | null {
  const query = useQuery({
    queryKey: queryKeys.billing.entitlements(),
    queryFn: getEntitlements,
    staleTime: 5 * 60 * 1000,
  });
  if (!query.data) return null;
  return query.data.features?.[feature] === true;
}
