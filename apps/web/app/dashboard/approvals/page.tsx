"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import TablePagination from "@/components/shared/TablePagination";

import { apiFetch } from "@/lib/api-rag";
import {
  approveReply,
  correctReviewMeaning,
  editReply,
  generateReply,
  regenerateReply,
  rejectReply,
  type ReviewInsight,
  type ReviewReplyDTO,
} from "@/lib/api-analytics";
import { useI18n } from "@/lib/i18n/I18nProvider";
import { buildReviewDecisions, type ReviewDecision } from "./review-decisions";

type ApprovalStatus = "pending" | "approved" | "rejected" | "all";

interface ApprovalSection {
  title?: string;
  text?: string;
}

interface ApprovalItem {
  id: string;
  kind: string;
  kind_label: string;
  status: string;
  target: Record<string, unknown>;
  title: string;
  text: string | null;
  sections: ApprovalSection[];
  citations: string[];
  warnings: string[];
  reviewer_note: string | null;
  editable: boolean;
  can_decide: boolean;
  created_at: string | null;
  updated_at: string | null;
  decided_at: string | null;
  decided_by: string | null;
  decision_note: string | null;
  executed_at: string | null;
  execution_kind: string | null;
  executable: boolean;
  will_execute: boolean;
  execution_attempts: number;
  result_ref: Record<string, unknown> | null;
  error: string | null;
}

interface ApprovalListResponse {
  items: ApprovalItem[];
  total?: number;
  next_cursor?: string | null;
}

interface DecisionResponse {
  request: ApprovalItem;
  executed: boolean;
  queued?: boolean;
  message: string;
}

/** One review needing a human decision: either an AI draft to approve or a
 *  low-confidence review that needs a reply generated or marked reviewed. */
type DecisionType = "all" | "reviews" | "needs_human" | "actions";

const COPY = {
  en: {
    title: "Approvals",
    subtitle:
      "Drafts and action requests prepared by connected AI assistants. Draft-only requests record your decision; executable requests run after you approve and still re-check permissions and policy gates. Nothing is sent or published without your approval.",
    tabs: {
      pending: "Pending",
      approved: "Approved",
      rejected: "Rejected",
      all: "All",
    } as Record<ApprovalStatus, string>,
    refresh: "Refresh",
    allTypes: "All decisions",
    reviewType: "Review decisions",
    needsHumanType: "Needs human (low confidence)",
    actionType: "AI actions",
    reviewHeading: "Review decisions",
    reviewDraft: "AI-drafted reply",
    reviewNeedsHuman: "Reply is not drafted (low confidence)",
    reviewNotPublished: "Reply is not published",
    reviewFailure: "Publish failed",
    openReview: "Open review",
    retryDraft: "Regenerate draft",
    approvePublish: "Approve & publish",
    discard: "Discard",
    generateDraft: "Generate draft",
    markReviewed: "Mark reviewed",
    saveEdit: "Save edit",
    reviewApproved: "Reply approved and published.",
    reviewDiscarded: "Draft discarded. Nothing was published.",
    reviewGenerated: "Draft generated. Approve it to publish.",
    reviewReviewed: "Marked as reviewed.",
    loading: "Loading drafts…",
    paginationAria: "Approval pagination",
    empty: "No drafts match this filter.",
    loadFail: "Could not load drafts.",
    decideFail: "Could not record the decision.",
    created: "Created",
    target: "Target",
    reviewerNote: "Reviewer note",
    citations: "Grounding / citations",
    warnings: "Warnings",
    draftText: "Draft text",
    proposedChanges: "Proposed change",
    editHint: "You can edit single-text drafts before approving.",
    sections: "Draft sections",
    decisionNote: "Note for the audit trail (optional)",
    decisionNotePh: "e.g. tweaked wording, approved for follow-up",
    approve: "Approve",
    approveExecute: "Approve & execute",
    willExecute:
      "Approving carries out this request. Nothing is sent or published before you approve.",
    executedLabel: "Execution result",
    executionDetails: "Execution details",
    executionFailed: "Execution failed",
    queuedNote:
      "Queued for background execution. This page refreshes automatically until it finishes.",
    runningNote:
      "Running in the background. This page refreshes automatically until it finishes.",
    reject: "Reject",
    approving: "Approving…",
    rejecting: "Rejecting…",
    decided: "Decision recorded",
    decidedBy: "Decided",
    approvedNotice:
      "Approved. No message was sent or published; this draft records your decision only.",
    rejectedNotice: "Rejected. Nothing was sent or published.",
    noPermission: "You do not have permission to decide this draft or its branch.",
    notEditable: "Multi-section drafts cannot be edited here; reject and regenerate instead.",
    statusLabels: {
      pending: "Pending",
      approved: "Approved",
      queued: "Queued",
      rejected: "Rejected",
      executed: "Completed",
      failed: "Failed",
      cancelled: "Cancelled",
      executing: "Running",
    } as Record<string, string>,
  },
  ar: {
    title: "الموافقات",
    subtitle:
      "مسودات وطلبات إجراء أعدّها مساعدو الذكاء الاصطناعي المرتبطون. الطلبات التي تسجّل القرار فقط تكتفي بالموافقة، أما الطلبات القابلة للتنفيذ فتعمل بعد موافقتك مع إعادة التحقق من الصلاحيات والسياسات. لا يُرسل أو يُنشر شيء دون موافقتك.",
    tabs: {
      pending: "قيد الانتظار",
      approved: "موافق عليها",
      rejected: "مرفوضة",
      all: "الكل",
    } as Record<ApprovalStatus, string>,
    refresh: "تحديث",
    allTypes: "كل القرارات",
    reviewType: "قرارات التقييمات",
    needsHumanType: "تحتاج تدخلاً بشرياً (ثقة منخفضة)",
    actionType: "إجراءات الذكاء الاصطناعي",
    reviewHeading: "قرارات التقييمات",
    reviewDraft: "رد مسوّد بالذكاء الاصطناعي",
    reviewNeedsHuman: "الرد غير مُصاغ (ثقة منخفضة)",
    reviewNotPublished: "الرد غير منشور",
    reviewFailure: "فشل النشر",
    openReview: "فتح التقييم",
    retryDraft: "إعادة صياغة المسودة",
    approvePublish: "موافقة ونشر",
    discard: "تجاهل",
    generateDraft: "إنشاء مسودة",
    markReviewed: "تحديد كمُراجَع",
    saveEdit: "حفظ التعديل",
    reviewApproved: "تمت الموافقة على الرد ونشره.",
    reviewDiscarded: "تم تجاهل المسودة. لم يُنشر شيء.",
    reviewGenerated: "تم إنشاء المسودة. وافق عليها للنشر.",
    reviewReviewed: "تم تحديده كمُراجَع.",
    loading: "جارٍ تحميل المسودات…",
    paginationAria: "????? ??????????",
    empty: "لا توجد مسودات تطابق هذا الفلتر.",
    loadFail: "تعذّر تحميل المسودات.",
    decideFail: "تعذّر تسجيل القرار.",
    created: "أُنشئت",
    target: "الهدف",
    reviewerNote: "ملاحظة المقيّم",
    citations: "المصادر / الأساس",
    warnings: "تنبيهات",
    draftText: "نص المسودة",
    proposedChanges: "التغيير المقترح",
    editHint: "يمكنك تعديل المسودات النصية قبل الموافقة.",
    sections: "أقسام المسودة",
    decisionNote: "ملاحظة لسجل التدقيق (اختياري)",
    decisionNotePh: "مثال: تم تعديل الصياغة، موافقة للمتابعة",
    approve: "موافقة",
    approveExecute: "موافقة وتنفيذ",
    willExecute:
      "الموافقة تنفّذ هذا الطلب. لا يُرسل أو يُنشر أي شيء قبل موافقتك.",
    executedLabel: "نتيجة التنفيذ",
    executionDetails: "تفاصيل التنفيذ",
    executionFailed: "فشل التنفيذ",
    queuedNote:
      "في قائمة الانتظار للتنفيذ في الخلفية. تُحدَّث هذه الصفحة تلقائياً حتى الانتهاء.",
    runningNote:
      "قيد التشغيل في الخلفية. تُحدَّث هذه الصفحة تلقائياً حتى الانتهاء.",
    reject: "رفض",
    approving: "جارٍ الموافقة…",
    rejecting: "جارٍ الرفض…",
    decided: "سُجّل القرار",
    decidedBy: "القرار",
    approvedNotice:
      "تمت الموافقة. لم تُرسل أي رسالة ولم يُنشر شيء؛ هذه المسودة تسجّل قرارك فقط.",
    rejectedNotice: "تم الرفض. لم يُرسل أو يُنشر شيء.",
    noPermission: "ليست لديك صلاحية لاتخاذ قرار بشأن هذه المسودة أو فرعها.",
    notEditable: "المسودات متعددة الأقسام لا يمكن تعديلها هنا؛ ارفضها وأعد إنشاءها.",
    statusLabels: {
      pending: "قيد الانتظار",
      approved: "موافق عليها",
      queued: "في قائمة الانتظار",
      rejected: "مرفوضة",
      executed: "مكتملة",
      failed: "فشلت",
      cancelled: "ملغاة",
      executing: "قيد التشغيل",
    } as Record<string, string>,
  },
};

function statusClass(status: string): string {
  if (status === "pending" || status === "queued") {
    return "bg-amber-500/15 text-amber-800 dark:text-amber-300";
  }
  if (status === "executing") {
    return "bg-sky-500/15 text-sky-700 dark:text-sky-300";
  }
  if (status === "approved" || status === "executed") {
    return "bg-emerald-600/15 text-emerald-700 dark:text-emerald-300";
  }
  if (status === "rejected" || status === "failed") {
    return "bg-red-500/15 text-red-700 dark:text-red-300";
  }
  return "bg-ink/[0.06] text-ink/65 dark:bg-fog/[0.08] dark:text-fog/65";
}

function formatWhen(value: string | null, locale: string): string {
  if (!value) return "-";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString(locale === "ar" ? "ar-SA-u-nu-latn" : undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

// Arabic labels for the backend's English KIND_LABELS. Falls back to the
// server label (or raw kind) for anything not listed.
const AR_KIND_LABELS: Record<string, string> = {
  dm_reply: "مسودة رد رسالة مباشرة",
  comment_reply: "مسودة رد تعليق",
  mention_reply: "مسودة رد إشارة",
  review_request: "مسودة طلب تقييم",
  content_calendar: "تقويم المحتوى",
  campaign_pack: "حزمة حملة",
  review_reply_publish: "نشر رد على تقييم",
  comment_reply_publish: "نشر رد على تعليق",
  comment_moderation: "إدارة تعليق",
  mention_reply_publish: "نشر رد إشارة",
  dm_reply_publish: "إرسال رد رسالة مباشرة",
  post_publish: "نشر منشور",
  review_request_send: "إرسال طلب تقييم",
  report_generate: "إنشاء التقرير الشهري",
  hours_update: "تحديث ساعات العمل",
  location_details_update: "تحديث تفاصيل الموقع",
  services_update: "تحديث الخدمات",
  guard_restore: "استعادة تغييرات ملف Google",
  google_media_add: "إضافة صورة إلى Google",
  google_media_delete: "حذف صورة من Google",
  google_post_update: "تحديث منشور Google",
  google_post_delete: "حذف منشور Google",
  competitor_refresh: "تحديث المنافسين",
  review_reply_edit: "تعديل رد Google",
  review_reply_delete: "حذف رد Google",
  review_reply_batch_publish: "نشر ردود Google دفعة واحدة",
  google_action_link_create: "إضافة رابط إجراء",
  google_action_link_update: "تحديث رابط إجراء",
  google_action_link_delete: "حذف رابط إجراء",
  google_open_override: "تغيير حالة الفتح/الإغلاق",
  local_rank_scan: "تشغيل مسح شبكة الترتيب",
  ai_visibility_scan: "تشغيل مسح ظهور الذكاء الاصطناعي",
};

const TARGET_KEY_LABELS: Record<"en" | "ar", Record<string, string>> = {
  en: {
    channel_id: "Channel",
    thread_id: "Thread",
    reply_id: "Reply",
    days: "Days",
    place_id: "Place",
    alert_id: "Alert",
    change_ids: "Changes",
    location_id: "Location",
    campaign_id: "Campaign",
  },
  ar: {
    channel_id: "القناة",
    thread_id: "المحادثة",
    reply_id: "الرد",
    days: "الأيام",
    place_id: "المكان",
    alert_id: "التنبيه",
    change_ids: "التغييرات",
    location_id: "الموقع",
    campaign_id: "الحملة",
  },
};

// Internal identifiers are never shown on the approval card; only readable
// target fields (e.g. a thread or location name) are surfaced.
const ID_TARGET_KEYS = new Set(["id", "channel_id", "thread_id", "reply_id", "place_id", "alert_id", "location_id", "campaign_id", "change_ids"]);

const AR_APPROVAL_TITLES: Array<[RegExp, string]> = [
  [/^Publish reply to (.+?) review at (.+)$/u, "نشر الرد على تقييم $1 في $2"],
  [/^Edit reply to (.+?) review at (.+)$/u, "تعديل الرد على تقييم $1 في $2"],
  [/^Delete Google reply to (.+?) review at (.+)$/u, "حذف رد Google على تقييم $1 في $2"],
  [/^Publish (\d+) review replies - (.+)$/u, "نشر $1 ردود على التقييمات - $2"],
  [/^Send review request via (.+)$/u, "إرسال طلب تقييم عبر $1"],
];

const AR_APPROVAL_WARNINGS: Record<string, string> = {
  "Publishing sends the public reply to Google; approval re-checks that the reply is still pending.":
    "ينشر الرد العلني على Google؛ ويعيد الاعتماد التحقق من أن الرد لا يزال بانتظار الموافقة.",
  "Nothing is posted until you approve in Sayvors.":
    "لا يُنشر أي شيء حتى توافق في Sayvors.",
  "Approving updates the public reply on Google (or publishes the edited draft).":
    "الموافقة تحدّث الرد العلني على Google (أو تنشر المسودة المعدّلة).",
  "Google moderates review replies; a rejected update is reported visibly and the reply row is marked failed.":
    "تراجع Google الردود على التقييمات؛ يُعرض الرفض بوضوح وتُعلَّم صف الرد كفاشل.",
  "Nothing is changed until you approve in Sayvors.":
    "لا يتغيّر شيء حتى توافق في Sayvors.",
  "Approving publishes {count} replies sequentially to Google.":
    "الموافقة تنشر {count} رداً بالتتابع على Google.",
};

function localizeApprovalTitle(title: string, localeKey: "en" | "ar"): string {
  if (localeKey !== "ar") return title;
  for (const [pattern, replacement] of AR_APPROVAL_TITLES) {
    if (pattern.test(title)) return title.replace(pattern, replacement);
  }
  return title;
}

function localizeApprovalWarning(warning: string, localeKey: "en" | "ar"): string {
  if (localeKey !== "ar") return warning;
  return AR_APPROVAL_WARNINGS[warning] ?? warning;
}

function targetSummary(target: Record<string, unknown>, localeKey: "en" | "ar"): string {
  const parts: string[] = [];
  const labels = TARGET_KEY_LABELS[localeKey];
  for (const [key, value] of Object.entries(target || {})) {
    if (value === null || value === undefined || value === "") continue;
    if (ID_TARGET_KEYS.has(key) || key.endsWith("_id") || key.endsWith("_ids")) continue;
    const label = labels[key] ?? key;
    if (Array.isArray(value)) {
      if (value.length) parts.push(`${label}: ${value.join(", ")}`);
    } else {
      parts.push(`${label}: ${String(value)}`);
    }
  }
  return parts.slice(0, 4).join(" · ");
}

export default function ApprovalsPage({
  initialStatus = "pending",
}: { initialStatus?: ApprovalStatus } = {}) {
  const { locale } = useI18n();
  const localeKey = locale === "ar" ? "ar" : "en";
  const copy = COPY[localeKey];
  const [status, setStatus] = useState<ApprovalStatus>(initialStatus);
  const [items, setItems] = useState<ApprovalItem[] | null>(null);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [reviewPage, setReviewPage] = useState(1);
  const [reviewPageSize, setReviewPageSize] = useState(10);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [typeFilter, setTypeFilter] = useState<DecisionType>("all");
  const [reviewDecisions, setReviewDecisions] = useState<ReviewDecision[] | null>(null);
  const [reviewEdits, setReviewEdits] = useState<Record<string, string>>({});
  const [reviewBusy, setReviewBusy] = useState<string | null>(null);
  const requestSeq = useRef(0);

  // Read the optional ?type=reviews deep link once (Reviews links here).
  useEffect(() => {
    const raw = new URLSearchParams(window.location.search).get("type");
    if (raw === "reviews" || raw === "needs_human" || raw === "actions") setTypeFilter(raw);
  }, []);

  const loadReviewDecisions = useCallback(async () => {
    try {
      const [channelsData, insightsData] = await Promise.all([
        apiFetch("/api/v1/channels?limit=100") as Promise<{
          channels?: Array<{ id: string; display_name?: string | null }>;
        }>,
        // `status=unanswered` excludes replied and skipped reviews at the
        // source; posted replies are also fetched below as a second guard.
        apiFetch("/api/v1/analytics/reviews/insights?status=unanswered&limit=200") as Promise<{
          items?: ReviewInsight[];
        }>,
      ]);
      const channels = channelsData.channels ?? [];
      const insights = insightsData.items ?? [];
      // Fetch posted replies too: a review with a live reply must never appear
      // as "Reply is not drafted (low confidence)" even if the insight's
      // needs_human flag was never cleared.
      const replyLists = await Promise.all(
        channels.flatMap((ch) =>
          ["pending_approval", "failed", "posted"].map(async (status) => {
            try {
              const r = (await apiFetch(
                `/api/v1/channels/${encodeURIComponent(ch.id)}/reviews?status=${status}&limit=100`,
              )) as { replies?: ReviewReplyDTO[] };
              return (r.replies ?? []).map((reply) => ({ ...reply, status }));
            } catch {
              return [];
            }
          }),
        ),
      );
      setReviewDecisions(
        buildReviewDecisions({ channels, insights, replies: replyLists.flat() }),
      );
    } catch {
      setReviewDecisions([]);
    }
  }, []);

  const loadPage = useCallback(
    async (wanted: ApprovalStatus, options?: { silent?: boolean }) => {
      const silent = options?.silent === true;
      const seq = ++requestSeq.current;
      if (!silent) {
        setError(null);
        setLoading(true);
      }
      try {
        const params = new URLSearchParams();
        if (wanted !== "all") {
          params.set("status", wanted === "approved" ? "decided" : wanted);
        }
        params.set("limit", String(pageSize));
        params.set("offset", String((page - 1) * pageSize));
        const data = (await apiFetch(
          `/api/v1/mcp/approvals?${params.toString()}`,
        )) as ApprovalListResponse;
        if (seq !== requestSeq.current) return;
        setItems(data.items);
        setTotal(data.total ?? data.items.length);
      } catch (e) {
        if (seq !== requestSeq.current) return;
        if (silent) return;
        setError(e instanceof Error ? e.message : copy.loadFail);
        setItems([]);
        setTotal(0);
      } finally {
        if (!silent && seq === requestSeq.current) setLoading(false);
      }
    },
    [copy.loadFail, page, pageSize],
  );

  useEffect(() => {
    setEdits({});
    setNotes({});
    setPage(1);
    setReviewPage(1);
  }, [status, typeFilter]);

  useEffect(() => {
    void loadPage(status);
  }, [status, loadPage]);

  useEffect(() => {
    void loadReviewDecisions();
  }, [loadReviewDecisions]);

  const decideReview = async (row: ReviewDecision, action: "approve" | "discard" | "generate" | "reviewed" | "retry") => {
    if (reviewBusy) return;
    setReviewBusy(row.review_id);
    setError(null);
    setNotice(null);
    try {
      if (action === "approve" && row.draft) {
        const edited = (reviewEdits[row.review_id] || "").trim();
        if (edited && edited !== row.draft.reply_text) {
          await editReply(row.channel_id, row.draft.id, edited);
        }
        await approveReply(row.channel_id, row.draft.id);
        setNotice(copy.reviewApproved);
      } else if (action === "discard" && (row.draft || row.failed)) {
        const replyId = row.draft?.id ?? row.failedReplyId;
        if (!replyId) return;
        await rejectReply(row.channel_id, replyId);
        setNotice(copy.reviewDiscarded);
      } else if (action === "retry" && row.failed && row.failedReplyId) {
        await regenerateReply(row.channel_id, row.failedReplyId);
        setNotice(copy.reviewGenerated);
      } else if (action === "generate") {
        await generateReply(row.channel_id, {
          review_id: row.review_id,
          rating: row.rating ?? 5,
          review_text: row.review_text,
          reviewer_name: row.reviewer_name,
        });
        setNotice(copy.reviewGenerated);
      } else if (action === "reviewed" && row.insight_id) {
        await correctReviewMeaning(row.insight_id, { needs_human: false });
        setNotice(copy.reviewReviewed);
      }
      await loadReviewDecisions();
    } catch (e) {
      setError(e instanceof Error ? e.message : copy.decideFail);
    } finally {
      setReviewBusy(null);
    }
  };

  const hasInFlight = (items || []).some(
    (item) => item.status === "queued" || item.status === "executing",
  );
  useEffect(() => {
    if (!hasInFlight) return;
    const timer = window.setInterval(() => {
      void loadPage(status, { silent: true });
    }, 2000);
    return () => window.clearInterval(timer);
  }, [hasInFlight, status, loadPage]);

  const decide = async (item: ApprovalItem, decision: "approve" | "reject") => {
    if (busyId) return;
    setBusyId(item.id);
    setError(null);
    setNotice(null);
    try {
      const body: { decision: "approve" | "reject"; note?: string; text?: string } = {
        decision,
      };
      const note = (notes[item.id] || "").trim();
      if (note) body.note = note;
      if (decision === "approve" && item.editable && edits[item.id] !== undefined) {
        body.text = edits[item.id];
      }
      const result = (await apiFetch(
        `/api/v1/mcp/approvals/${encodeURIComponent(item.id)}/decision`,
        { method: "POST", body: JSON.stringify(body) },
      )) as DecisionResponse;
      setItems((current) =>
        current
          ? current.map((row) =>
              row.id === item.id ? result.request : row,
            )
          : current,
      );
      setEdits((current) => {
        const next = { ...current };
        delete next[item.id];
        return next;
      });
      if (item.executable) {
        setNotice(result.message);
        if (decision === "approve" && status === "pending") {
          setStatus("approved");
        }
      } else {
        setNotice(
          decision === "approve" ? copy.approvedNotice : copy.rejectedNotice,
        );
      }
      window.dispatchEvent(new Event("mcp-approvals-changed"));
    } catch (e) {
      setError(e instanceof Error ? e.message : copy.decideFail);
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="h-full overflow-y-auto">
      <div className="w-full px-4 pb-16 pt-4 sm:px-6 sm:pt-6">
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={() => {
            void loadPage(status);
            void loadReviewDecisions();
          }}
          disabled={loading}
          className="rounded-[8px] border border-ink/[0.12] bg-white px-3 py-1.5 text-[12px] font-semibold text-ink/70 transition hover:border-ink/25 disabled:opacity-50 dark:border-fog/[0.14] dark:bg-ink dark:text-fog/70 focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet/40"
        >
          {copy.refresh}
        </button>
        <div
          role="group"
          aria-label={copy.title}
          className="flex flex-wrap gap-1 rounded-[10px] border border-ink/[0.08] bg-white p-1 dark:border-fog/[0.1] dark:bg-ink"
        >
          {(["pending", "approved", "rejected", "all"] as ApprovalStatus[]).map(
            (tab) => (
              <button
                key={tab}
                type="button"
                aria-pressed={status === tab}
                onClick={() => {
                  setNotice(null);
                  setError(null);
                  setStatus(tab);
                }}
                className={`rounded-[8px] px-3 py-1.5 text-[12px] font-semibold transition focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet/40 ${
                  status === tab
                    ? "bg-deep-violet text-white"
                    : "text-ink/65 hover:bg-ink/[0.05] dark:text-fog/65 dark:hover:bg-fog/[0.08]"
                }`}
              >
                {copy.tabs[tab]}
              </button>
            ),
          )}
        </div>
        <select
          value={typeFilter}
          onChange={(e) => setTypeFilter(e.target.value as DecisionType)}
          aria-label={copy.allTypes}
          className="rounded-[8px] border border-ink/[0.08] bg-white px-2.5 py-1.5 text-[12px] font-semibold text-ink dark:border-fog/[0.1] dark:bg-ink dark:text-fog"
        >
          <option value="all">{copy.allTypes}</option>
          <option value="reviews">{copy.reviewType}</option>
          <option value="needs_human">{copy.needsHumanType}</option>
          <option value="actions">{copy.actionType}</option>
        </select>
      </div>

      {notice && (
        <p
          role="status"
          className="mb-3 rounded-[8px] border border-emerald-200 bg-emerald-50 px-3 py-2 text-[12px] font-medium text-emerald-800 dark:border-emerald-900/50 dark:bg-emerald-950/30 dark:text-emerald-300"
        >
          {notice}
        </p>
      )}
      {error && (
        <div
          role="alert"
          className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-[8px] border border-red-200 bg-red-50 px-3 py-2 text-[12px] font-medium text-red-700 dark:border-red-900/50 dark:bg-red-950/30 dark:text-red-300"
        >
          <span>{error}</span>
          <button
            type="button"
            onClick={() => void loadPage(status)}
            className="rounded-[8px] border border-red-300 px-2.5 py-1 text-[11px] font-semibold hover:bg-red-100 dark:border-red-800 dark:hover:bg-red-900/30 focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-red-500/40"
          >
            {copy.refresh}
          </button>
        </div>
      )}

      {(() => {
        const visibleReviews =
          (status === "pending" || status === "all") &&
          (typeFilter === "reviews" || typeFilter === "needs_human" || typeFilter === "all")
            ? (reviewDecisions ?? []).filter(
                (row) => typeFilter !== "needs_human" || row.needs_human,
              )
            : [];
        const visibleActions =
          typeFilter === "all" || typeFilter === "actions" ? items ?? [] : [];
        // Review decisions come from one bounded client-side fetch, so page
        // them locally; AI actions are paginated on the server below.
        const reviewFrom = (reviewPage - 1) * reviewPageSize;
        const pagedReviews = visibleReviews.slice(reviewFrom, reviewFrom + reviewPageSize);
        const showSkeleton = loading || reviewDecisions === null;
        if (showSkeleton) {
          return (
            <div className="mt-4 space-y-3" aria-label={copy.loading}>
              {[0, 1, 2].map((index) => (
                <div
                  key={index}
                  aria-hidden
                  className="h-28 animate-pulse rounded-[12px] bg-[var(--ui-sunken)]"
                />
              ))}
            </div>
          );
        }
        if (visibleReviews.length === 0 && visibleActions.length === 0) {
          return (
            <p className="mt-4 rounded-[12px] border border-ink/[0.07] bg-white px-4 py-8 text-center text-[12.5px] text-ink/65 dark:border-fog/[0.08] dark:bg-ink dark:text-fog/65">
              {copy.empty}
            </p>
          );
        }
        return (
          <>
            {pagedReviews.length > 0 && (
              <section className="mt-3 space-y-3" aria-label={copy.reviewHeading}>
                <h2 className="text-[12px] font-bold uppercase tracking-wide text-ink/60 dark:text-fog/60">
                  {copy.reviewHeading} ({visibleReviews.length})
                </h2>
                {pagedReviews.map((row) => {
                  const busy = reviewBusy === row.review_id;
                  const editValue =
                    reviewEdits[row.review_id] ?? row.draft?.reply_text ?? "";
                  return (
                    <div
                      key={row.review_id}
                      className="rounded-[12px] border border-ink/[0.08] bg-white p-4 dark:border-fog/[0.1] dark:bg-ink"
                    >
                      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] font-semibold text-ink/65 dark:text-fog/65">
                        <span className="rounded-full bg-deep-violet/10 px-2 py-0.5 text-deep-violet">
                          {row.draft
                            ? copy.reviewDraft
                            : row.failed
                              ? copy.reviewNotPublished
                              : copy.reviewNeedsHuman}
                        </span>
                        {row.branch && <span>{row.branch}</span>}
                        {row.reviewer_name && <span>· {row.reviewer_name}</span>}
                        {row.rating != null && (
                          <span aria-label={`${row.rating} / 5`} className="text-amber-600 dark:text-amber-400">
                            {"★".repeat(Math.max(1, Math.min(5, row.rating)))}
                          </span>
                        )}
                        {row.created_at && (
                          <span className="text-[10.5px] font-medium opacity-75">
                            · {formatWhen(row.created_at, locale)}
                          </span>
                        )}
                        {row.review_url && (
                          <a
                            href={row.review_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="ms-auto text-[11px] font-semibold text-deep-violet underline underline-offset-2 focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet/40"
                          >
                            {copy.openReview}
                          </a>
                        )}
                      </div>
                      {row.review_text && (
                        <blockquote className="mt-2.5 rounded-[8px] border-s-[3px] border-deep-violet/30 bg-[var(--ui-surface)] px-3 py-2 text-[12.5px] leading-relaxed text-ink dark:text-fog">
                          {row.review_text}
                        </blockquote>
                      )}
                      {row.failed && row.error && (
                        <p className="mt-2 text-[11.5px] font-medium text-red-700 dark:text-red-300">
                          {copy.reviewFailure}: {row.error}
                        </p>
                      )}
                      {row.draft && (
                        <textarea
                          value={editValue}
                          onChange={(e) =>
                            setReviewEdits((prev) => ({
                              ...prev,
                              [row.review_id]: e.target.value,
                            }))
                          }
                          rows={3}
                          aria-label={copy.draftText}
                          className="mt-3 w-full rounded-[8px] border border-ink/[0.1] bg-[var(--ui-surface)] p-2.5 text-[12px] text-ink outline-none focus:border-deep-violet/40 dark:border-fog/[0.12] dark:text-fog"
                        />
                      )}
                      <div className="mt-3 flex flex-wrap items-center gap-2">
                        {row.draft ? (
                          <>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => void decideReview(row, "approve")}
                              className="rounded-[8px] bg-deep-violet px-3 py-1.5 text-[12px] font-semibold text-white disabled:opacity-50"
                            >
                              {copy.approvePublish}
                            </button>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => void decideReview(row, "discard")}
                              className="rounded-[8px] border border-ink/[0.12] bg-white px-3 py-1.5 text-[12px] font-semibold text-ink/70 disabled:opacity-50 dark:border-fog/[0.12] dark:bg-ink dark:text-fog/70"
                            >
                              {copy.discard}
                            </button>
                          </>
                        ) : row.failed ? (
                          <>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => void decideReview(row, "retry")}
                              className="rounded-[8px] bg-deep-violet px-3 py-1.5 text-[12px] font-semibold text-white disabled:opacity-50"
                            >
                              {copy.retryDraft}
                            </button>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => void decideReview(row, "discard")}
                              className="rounded-[8px] border border-ink/[0.12] bg-white px-3 py-1.5 text-[12px] font-semibold text-ink/70 disabled:opacity-50 dark:border-fog/[0.12] dark:bg-ink dark:text-fog/70"
                            >
                              {copy.discard}
                            </button>
                          </>
                        ) : (
                          <>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => void decideReview(row, "generate")}
                              className="rounded-[8px] bg-deep-violet px-3 py-1.5 text-[12px] font-semibold text-white disabled:opacity-50"
                            >
                              {copy.generateDraft}
                            </button>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => void decideReview(row, "reviewed")}
                              className="rounded-[8px] border border-ink/[0.12] bg-white px-3 py-1.5 text-[12px] font-semibold text-ink/70 disabled:opacity-50 dark:border-fog/[0.12] dark:bg-ink dark:text-fog/70"
                            >
                              {copy.markReviewed}
                            </button>
                          </>
                        )}
                      </div>
                    </div>
                  );
                })}
              </section>
            )}
            {visibleReviews.length > reviewPageSize && (
              <div className="mt-3">
                <TablePagination
                  total={visibleReviews.length}
                  page={reviewPage}
                  pageSize={reviewPageSize}
                  onPageChange={setReviewPage}
                  onPageSizeChange={(size) => {
                    setReviewPageSize(size);
                    setReviewPage(1);
                  }}
                  ariaLabel={copy.paginationAria}
                />
              </div>
            )}
            {visibleActions.length > 0 && (
              <ul className="mt-3 space-y-3">
                {visibleActions.map((item) => {
            const editing = item.editable && item.can_decide && item.status === "pending";
            const currentText =
              edits[item.id] !== undefined ? edits[item.id] : item.text || "";
            const busy = busyId === item.id;
            return (
              <li
                key={item.id}
                className="rounded-[12px] border border-ink/[0.08] bg-white p-4 shadow-sm dark:border-fog/[0.1] dark:bg-ink"
              >
                <div className="flex flex-wrap items-start gap-2">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="rounded-full bg-deep-violet/10 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-deep-violet dark:text-violet-light">
                        {localeKey === "ar"
                          ? AR_KIND_LABELS[item.kind] ?? item.kind_label
                          : item.kind_label}
                      </span>
                      <span
                        className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide ${statusClass(item.status)}`}
                      >
                        {copy.statusLabels[item.status] || item.status}
                      </span>
                    </div>
                    <h2 dir="auto" className="mt-1.5 text-[14px] font-bold text-ink dark:text-fog">
                      {localizeApprovalTitle(item.title, localeKey)}
                    </h2>
                    <p className="mt-0.5 text-[11px] text-ink/65 dark:text-fog/65">
                      {copy.created}: {formatWhen(item.created_at, localeKey)}
                      {(() => {
                        const t = targetSummary(item.target, localeKey);
                        return t ? <> · {copy.target}: {t}</> : null;
                      })()}
                    </p>
                  </div>
                </div>

                {item.reviewer_note && (
                  <p className="mt-2 rounded-[8px] bg-[var(--ui-sunken)] px-3 py-2 text-[11.5px] text-ink/65 dark:bg-fog/[0.05] dark:text-fog/65">
                    <strong>{copy.reviewerNote}:</strong> <bdi dir="auto">{item.reviewer_note}</bdi>
                  </p>
                )}

                {item.warnings.length > 0 && (
                  <div className="mt-3 rounded-[8px] border border-amber-200 bg-amber-50 px-3 py-2 dark:border-amber-900/50 dark:bg-amber-950/25">
                    <p className="text-[10.5px] font-bold uppercase tracking-wide text-amber-800 dark:text-amber-300">
                      {copy.warnings}
                    </p>
                    <ul className="mt-1 list-inside list-disc space-y-0.5 text-[11.5px] leading-relaxed text-amber-900/80 dark:text-amber-200/80">
                      {item.warnings.map((warning) => (
                        <li key={warning}>{localizeApprovalWarning(warning, localeKey)}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {item.text && (
                  <div className="mt-3">
                    <label
                      htmlFor={`draft-${item.id}`}
                      className="block text-[10.5px] font-bold uppercase tracking-wide text-ink/65 dark:text-fog/65"
                    >
                      {item.executable ? copy.proposedChanges : copy.draftText}
                    </label>
                    {editing ? (
                      <>
                        <textarea
                          dir="auto"
                          id={`draft-${item.id}`}
                          value={currentText}
                          onChange={(event) =>
                            setEdits((current) => ({
                              ...current,
                              [item.id]: event.target.value,
                            }))
                          }
                          rows={4}
                          className="mt-1 w-full rounded-[10px] border border-ink/[0.12] bg-white px-3 py-2 text-[12.5px] leading-relaxed text-ink focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet/40 dark:border-fog/[0.14] dark:bg-ink dark:text-fog"
                        />
                        <p className="mt-0.5 text-[10.5px] text-ink/65 dark:text-fog/65">
                          {copy.editHint}
                        </p>
                      </>
                    ) : (
                      <p
                        id={`draft-${item.id}`}
                        dir="auto"
                        className="mt-1 whitespace-pre-wrap rounded-[10px] border border-ink/[0.08] bg-[var(--ui-sunken)] px-3 py-2 text-[12.5px] leading-relaxed text-ink/85 dark:border-fog/[0.08] dark:bg-fog/[0.04] dark:text-fog/85"
                      >
                        {item.text}
                      </p>
                    )}
                  </div>
                )}

                {item.sections.length > 0 && (
                  <div className="mt-3 space-y-2">
                    <p className="text-[10.5px] font-bold uppercase tracking-wide text-ink/65 dark:text-fog/65">
                      {copy.sections}
                    </p>
                    {item.sections.map((section, index) => (
                      <div
                        key={`${item.id}-${index}`}
                        className="rounded-[8px] border border-ink/[0.07] bg-[var(--ui-sunken)] p-3 dark:border-fog/[0.08] dark:bg-fog/[0.04]"
                      >
                        <p dir="auto" className="text-[12px] font-semibold text-ink dark:text-fog">
                          {section.title || `#${index + 1}`}
                        </p>
                        <p dir="auto" className="mt-1 whitespace-pre-wrap text-[12px] leading-relaxed text-ink/75 dark:text-fog/75">
                          {section.text || ""}
                        </p>
                      </div>
                    ))}
                    {!item.editable && item.status === "pending" && item.can_decide && (
                      <p className="text-[10.5px] text-ink/65 dark:text-fog/65">
                        {copy.notEditable}
                      </p>
                    )}
                  </div>
                )}

                {item.citations.length > 0 && (
                  <details className="mt-3 text-[11.5px] text-ink/60 dark:text-fog/60">
                    <summary className="cursor-pointer font-semibold">
                      {copy.citations}
                    </summary>
                    <ul className="mt-1 list-inside list-disc space-y-0.5">
                      {item.citations.map((citation) => (
                        <li key={citation} dir="auto">{citation}</li>
                      ))}
                    </ul>
                  </details>
                )}

                {item.status === "failed" && item.error && (
                  <div
                    role="alert"
                    className="mt-3 rounded-[8px] border border-red-200 bg-red-50 px-3 py-2 text-[11.5px] text-red-700 dark:border-red-900/50 dark:bg-red-950/30 dark:text-red-300"
                  >
                    <strong>{copy.executionFailed}:</strong> {item.error}
                  </div>
                )}
                {item.status === "executed" && item.result_ref && (
                  <div className="mt-3 rounded-[8px] bg-[var(--ui-sunken)] px-3 py-2 text-[11px] text-ink/60 dark:bg-fog/[0.05] dark:text-fog/60">
                    {typeof item.result_ref.summary === "string" &&
                      item.result_ref.summary.trim() && (
                        <p className="text-[11.5px] font-medium text-ink/80 dark:text-fog/80">
                          {copy.executedLabel}: {item.result_ref.summary}
                        </p>
                      )}
                    <p className="mt-1 break-words">
                      <strong>
                        {typeof item.result_ref.summary === "string" &&
                        item.result_ref.summary.trim()
                          ? copy.executionDetails
                          : copy.executedLabel}
                        :
                      </strong>{" "}
                      {JSON.stringify(item.result_ref)}
                    </p>
                  </div>
                )}

                {item.status === "pending" && item.will_execute && (
                  <p className="mt-3 rounded-[8px] border border-amber-200 bg-amber-50 px-3 py-2 text-[11.5px] leading-relaxed text-amber-900/80 dark:border-amber-900/50 dark:bg-amber-950/25 dark:text-amber-200/80">
                    {copy.willExecute}
                  </p>
                )}

                {item.status === "queued" && (
                  <p className="mt-3 rounded-[8px] border border-amber-200 bg-amber-50 px-3 py-2 text-[11.5px] leading-relaxed text-amber-900/80 dark:border-amber-900/50 dark:bg-amber-950/25 dark:text-amber-200/80">
                    {copy.queuedNote}
                  </p>
                )}
                {item.status === "executing" && (
                  <p className="mt-3 rounded-[8px] border border-sky-200 bg-sky-50 px-3 py-2 text-[11.5px] leading-relaxed text-sky-900/80 dark:border-sky-900/50 dark:bg-sky-950/25 dark:text-sky-200/80">
                    {copy.runningNote}
                  </p>
                )}

                {item.status === "pending" && item.can_decide && (
                  <div className="mt-4 border-t border-ink/[0.07] pt-3 dark:border-fog/[0.08]">
                    <label
                      htmlFor={`note-${item.id}`}
                      className="block text-[10.5px] font-bold uppercase tracking-wide text-ink/65 dark:text-fog/65"
                    >
                      {copy.decisionNote}
                    </label>
                    <input
                      id={`note-${item.id}`}
                      value={notes[item.id] || ""}
                      onChange={(event) =>
                        setNotes((current) => ({
                          ...current,
                          [item.id]: event.target.value,
                        }))
                      }
                      placeholder={copy.decisionNotePh}
                      maxLength={1000}
                      className="mt-1 w-full rounded-[10px] border border-ink/[0.12] bg-white px-3 py-2 text-[12px] text-ink outline-none focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet/40 dark:border-fog/[0.14] dark:bg-ink dark:text-fog"
                    />
                    <div className="mt-2 flex flex-wrap gap-2">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void decide(item, "approve")}
                        className="rounded-[8px] bg-deep-violet px-4 py-2 text-[12px] font-bold text-white transition hover:bg-deep-violet/90 disabled:opacity-50 focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet/40"
                      >
                        {busy
                          ? copy.approving
                          : item.will_execute
                            ? copy.approveExecute
                            : copy.approve}
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => void decide(item, "reject")}
                        className="rounded-[8px] border border-red-300 px-4 py-2 text-[12px] font-semibold text-red-700 transition hover:bg-red-50 disabled:opacity-50 dark:border-red-900/60 dark:text-red-300 dark:hover:bg-red-950/30 focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-red-500/40"
                      >
                        {busy ? copy.rejecting : copy.reject}
                      </button>
                    </div>
                  </div>
                )}

                {item.status === "pending" && !item.can_decide && (
                  <p className="mt-3 rounded-[8px] bg-[var(--ui-sunken)] px-3 py-2 text-[11.5px] text-ink/65 dark:bg-fog/[0.05] dark:text-fog/65">
                    {copy.noPermission}
                  </p>
                )}

                {item.status !== "pending" && (
                  <p className="mt-3 text-[11.5px] text-ink/65 dark:text-fog/65">
                    <strong>{copy.decided}:</strong>{" "}
                    {formatWhen(item.decided_at, localeKey)}
                    {item.decision_note ? ` · ${item.decision_note}` : ""}
                  </p>
                )}
              </li>
            );
          })}
              </ul>
            )}
          </>
        );
      })()}

      {(typeFilter === "all" || typeFilter === "actions") && (
        <div className="mt-4">
          <TablePagination
            total={total}
            page={page}
            pageSize={pageSize}
            onPageChange={setPage}
            onPageSizeChange={(size) => {
              setPageSize(size);
              setPage(1);
            }}
            ariaLabel={copy.paginationAria}
          />
        </div>
      )}
      </div>
    </div>
  );
}
