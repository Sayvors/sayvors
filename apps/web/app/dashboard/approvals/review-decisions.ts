/**
 * Pure builder for the unified Approvals review-decision queue.
 *
 * A review may appear in three data sources: the enriched insight (which can
 * carry a sticky `meaning.needs_human` flag), the reply list (pending, failed,
 * or already posted), and branch metadata. Kept pure so the exclusion rules
 * are testable without network mocks.
 *
 * Review context (rating, review_text, reviewer_name, review_url) can come
 * from either source: insights are capped at 200 rows, while reply rows carry
 * the same context from Google, so the reply is the fallback when no insight
 * matched. Without that fallback most cards are blank.
 */

export interface ReviewInsightRow {
  id: string;
  review_id: string;
  channel_id: string;
  rating?: number | null;
  reviewer_name?: string | null;
  review_text?: string | null;
  created_at?: string | null;
  skipped?: boolean | null;
  removed_at?: string | null;
  meaning?: { needs_human?: boolean | null } | null;
}

export interface ReviewReplyRow {
  id: string;
  review_id: string;
  channel_id: string;
  rating?: number | null;
  review_text?: string | null;
  reviewer_name?: string | null;
  review_url?: string | null;
  reply_text?: string | null;
  error?: string | null;
  created_at?: string | null;
  status?: string | null;
}

export interface ReviewDecision {
  review_id: string;
  insight_id: string | null;
  channel_id: string;
  branch: string | null;
  rating: number | null;
  reviewer_name: string | null;
  review_text: string | null;
  review_url: string | null;
  error: string | null;
  draft: ReviewReplyRow | null;
  needs_human: boolean;
  failed: boolean;
  failedReplyId: string | null;
  created_at: string;
}

const ACTIONABLE_REPLY_STATUSES = new Set(["pending_approval", "failed"]);
const ANSWERED_REPLY_STATUSES = new Set(["posted", "approved"]);

/**
 * Build one actionable card per review that still needs a decision.
 *
 * Already-answered reviews are excluded even when the insight's
 * `needs_human` flag was never cleared, and skipped/removed reviews are never
 * surfaced. A pending draft wins over a failed draft for the same review.
 */
export function buildReviewDecisions({
  channels,
  insights,
  replies,
}: {
  channels: Array<{ id: string; display_name?: string | null }>;
  insights: ReviewInsightRow[];
  replies: ReviewReplyRow[];
}): ReviewDecision[] {
  const branchOf = new Map(channels.map((c) => [c.id, c.display_name || null]));
  const insightOf = new Map(insights.map((i) => [i.review_id, i]));
  const answered = new Set<string>();
  const drafts = new Map<string, ReviewReplyRow>();
  const failures = new Map<string, ReviewReplyRow>();

  for (const reply of replies) {
    const status = reply.status || "";
    if (ANSWERED_REPLY_STATUSES.has(status)) {
      answered.add(reply.review_id);
    } else if (ACTIONABLE_REPLY_STATUSES.has(status)) {
      const map = status === "pending_approval" ? drafts : failures;
      // Keep the newest reply for each status.
      const current = map.get(reply.review_id);
      if (!current || (reply.created_at || "") >= (current.created_at || "")) {
        map.set(reply.review_id, reply);
      }
    }
  }

  const byReview = new Map<string, ReviewDecision>();
  const makeBase = (
    reviewId: string,
    channelId: string,
    createdAt: string,
    reply?: ReviewReplyRow,
  ): Omit<ReviewDecision, "draft" | "needs_human" | "failed" | "failedReplyId"> => {
    const insight = insightOf.get(reviewId);
    return {
      review_id: reviewId,
      insight_id: insight?.id ?? null,
      channel_id: channelId,
      branch: branchOf.get(channelId) ?? null,
      rating: insight?.rating ?? reply?.rating ?? null,
      reviewer_name: insight?.reviewer_name ?? reply?.reviewer_name ?? null,
      review_text: insight?.review_text ?? reply?.review_text ?? null,
      review_url: reply?.review_url ?? null,
      error: reply?.error ?? null,
      created_at: createdAt || insight?.created_at || reply?.created_at || "",
    };
  };

  for (const [reviewId, reply] of drafts) {
    if (answered.has(reviewId)) continue;
    byReview.set(reviewId, {
      ...makeBase(reviewId, reply.channel_id, reply.created_at || "", reply),
      draft: reply,
      needs_human: false,
      failed: false,
      failedReplyId: null,
    });
  }
  for (const [reviewId, reply] of failures) {
    if (answered.has(reviewId) || byReview.has(reviewId)) continue;
    byReview.set(reviewId, {
      ...makeBase(reviewId, reply.channel_id, reply.created_at || "", reply),
      draft: null,
      needs_human: false,
      failed: true,
      failedReplyId: reply.id,
    });
  }
  for (const insight of insights) {
    if (insight.skipped || insight.removed_at) continue;
    if (!insight.meaning?.needs_human) continue;
    if (answered.has(insight.review_id) || byReview.has(insight.review_id)) continue;
    byReview.set(insight.review_id, {
      ...makeBase(insight.review_id, insight.channel_id, insight.created_at || ""),
      draft: null,
      needs_human: true,
      failed: false,
      failedReplyId: null,
    });
  }

  return [...byReview.values()].sort((a, b) =>
    a.created_at < b.created_at ? 1 : a.created_at > b.created_at ? -1 : 0,
  );
}
