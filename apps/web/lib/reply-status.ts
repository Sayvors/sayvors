/** A draft waiting for approval is not a reply on Google.

 * Older rows can carry a stale `replied` flag from a pending-draft event, so
 * derive the display state from the response rows we actually hold. A review
 * answered outside Sayvors has no row and keeps its stored flag.
 */
export function isReplyLive(
  replied: boolean,
  replyId: string | undefined,
  status: string | undefined,
  publishedReplyId: string | undefined,
): boolean {
  if (!replied) return false;
  if (!replyId) return true;
  return status === "posted" || Boolean(publishedReplyId);
}
