/**
 * Pilot stage policy (Q2).
 *
 * Pilot partners sign in to the dashboard before commercial pricing is
 * published. Keep plan prices, trial credit and dollar amounts out of the
 * dashboard UI while this is true; credits are shown as Sayvors Credits (SC)
 * where a balance must stay visible. Flip when pricing goes public.
 *
 * The seven pilot surfaces are granted per account through the existing
 * subscription `features_override` (resolved by /api/v1/billing/entitlements).
 * When a pilot surface is not granted it is hidden from navigation; when it is
 * granted it carries a "Pilot" badge so the owner knows its stage.
 */
export const HIDE_PRICING = true;

/** Pilot surfaces named in Q2, mapped to canonical catalog feature keys. */
export const PILOT_SURFACES = {
  rankGrid: ["benchmarking"],
  aiVisibility: ["benchmarking", "growth"],
  reports: ["reports"],
  whatsappSocialInbox: ["social_inbox"],
  leads: ["leads"],
  reviewRequests: ["review_requests"],
  websiteAudit: ["crawler", "integrations_api"],
} as const;

/** Features labelled "(in pilot)" on plan cards and gated by billing gates. */
export const PILOT_FEATURES = new Set<string>(
  Object.values(PILOT_SURFACES).flat(),
);

/** Whether a feature is still in pilot (must not be sold as an upgrade). */
export function isPilotFeature(feature: string | null | undefined): boolean {
  return !!feature && PILOT_FEATURES.has(feature);
}

/** True when any of a tab/section's feature keys is granted and in pilot. */
export function hasGrantedPilotFeature(
  keys?: readonly string[],
  features?: Record<string, boolean> | null,
): boolean {
  if (!keys?.length || !features) return false;
  return keys.some((key) => PILOT_FEATURES.has(key) && features[key] === true);
}
