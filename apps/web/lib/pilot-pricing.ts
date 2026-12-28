/**
 * Pilot partners sign in to the dashboard before commercial pricing is
 * published. Keep plan prices, trial credit and dollar amounts out of the
 * dashboard UI while this is true; credits are shown as Sayvors Credits (SC)
 * where a balance must stay visible. Flip when pricing goes public.
 */
export const HIDE_PRICING = true;

/** Marketing website features labelled "(in pilot)" on plan cards. */
export const PILOT_FEATURES = new Set([
  "reports",
  "messaging",
  "social_inbox",
  "leads",
  "review_requests",
  "integrations_api",
]);

/** Whether a plan feature is still in pilot (must not be sold as an upgrade). */
export function isPilotFeature(feature: string | null | undefined): boolean {
  return !!feature && PILOT_FEATURES.has(feature);
}
