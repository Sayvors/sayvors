"use client";

import { useEffect, useState } from "react";

import { apiFetch } from "@/lib/api-rag";
import { useI18n } from "@/lib/i18n/I18nProvider";

/**
 * Facebook Page settings.
 *
 * Only what the platform can actually do is offered as a switch:
 * - DMs: the AI answer switch (auto_reply_configs.enabled, the same row the
 *   inbox assistant reads). Messenger has a 24h reply window, so the card
 *   says so instead of pretending it can message anyone anytime.
 * - Comments: there is no comment automation for Facebook yet, so this is
 *   honest copy plus a jump to the Comments tab - never a fake toggle.
 * - The Page identity / connection facts, read-only (Meta has no profile
 *   write API for Pages).
 */

const COPY = {
  en: {
    title: "Settings",
    sub: "What the AI may do on its own for this Page, and what is connected.",
    dms: "Messenger DMs",
    dmsHint: "The AI answers incoming Messenger messages with your business facts. Handing a thread to a human pauses it automatically.",
    aiDms: "AI answers DMs",
    window: "Meta only allows a business reply within 24 hours of the customer's last message. Older ones are stored but never answered.",
    comments: "Comments",
    commentsHint: "Autopilot reads each new comment: it answers questions and complaints, hides spam, and sends anything uncertain to you.",
    autopilot: "Comment Autopilot",
    reply: "Reply to comments",
    hide: "Hide spam and abuse",
    hideHint: "Criticism is never hidden - only spam, scams and abuse.",
    dryRun: "Dry run",
    dryRunHint: "Record what the AI would do without posting or hiding.",
    postContext: "Read the post being commented on",
    postContextHint: "The AI knows the caption and type of the post, so 'is this available?' is answered in context.",
    threadContext: "Read the comment being replied to",
    threadContextHint: "In a thread, the AI sees the earlier comment it answers.",
    prefilter: "Skip comments that need no reply",
    prefilterHint: "Emoji-only comments, your own comments and bare thank-yous are settled without calling the AI.",
    openComments: "Open Comments",
    page: "Connected Page",
    pageId: "Page ID",
    noChannel: "No Facebook channel found for this Page yet - connect it from Channels.",
    saved: "Saved.",
    saveFail: "Could not save.",
    loadFail: "Could not load the settings.",
    on: "On",
    off: "Off",
  },
  ar: {
    title: "الإعدادات",
    sub: "ما يمكن للذكاء الاصطناعي فعله تلقائياً لهذه الصفحة، وما هو متصل.",
    dms: "رسائل Messenger",
    dmsHint: "الذكاء الاصطناعي يرد على رسائل Messenger الواردة بمعلومات نشاطك. عندما يتولى شخص المحادثة يتوقف تلقائياً.",
    aiDms: "الذكاء الاصطناعي يرد على الرسائل",
    window: "Meta تسمح برد النشاط فقط خلال 24 ساعة من آخر رسالة للعميل. الأقدم تُحفظ ولا تُجاب أبداً.",
    comments: "التعليقات",
    commentsHint: "الطيار الآلي يقرأ كل تعليق جديد: يجيب الأسئلة والشكاوى، يخفي السبام، ويرسل ما هو غير واضح إليك.",
    autopilot: "الطيار الآلي للتعليقات",
    reply: "الرد على التعليقات",
    hide: "إخفاء السبام والإساءة",
    hideHint: "النقد لا يُخفى أبداً — فقط السبام والاحتيال والإساءة.",
    dryRun: "تشغيل تجريبي",
    dryRunHint: "سجّل ما سيفعله الذكاء الاصطناعي دون نشر أو إخفاء.",
    postContext: "قراءة المنشور الذي عليه التعليق",
    postContextHint: "يعرف الذكاء الاصطناعي نص المنشور ونوعه، فيُجاب «هل هذا متوفر؟» في سياقه.",
    threadContext: "قراءة التعليق الذي يُرَد عليه",
    threadContextHint: "في المحادثة المتسلسلة يرى الذكاء الاصطناعي التعليق السابق الذي يجيب عليه.",
    prefilter: "تخطّي التعليقات التي لا تحتاج رداً",
    prefilterHint: "التعليقات الرمزية فقط، وتعليقاتك أنت، والشكر المجرّد تُحسم دون استدعاء الذكاء الاصطناعي.",
    openComments: "فتح التعليقات",
    page: "الصفحة المتصلة",
    pageId: "معرّف الصفحة",
    noChannel: "لا توجد قناة Facebook لهذه الصفحة بعد — اربطها من القنوات.",
    saved: "تم الحفظ.",
    saveFail: "تعذّر الحفظ.",
    loadFail: "تعذّر تحميل الإعدادات.",
    on: "مفعّل",
    off: "مغلق",
  },
} as const;

type Copy = (typeof COPY)["en"];

const PANEL = "ui-panel bg-[var(--ui-surface)] p-5";
const FOCUS =
  "focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-[var(--ui-ink)]";

interface CommentAutomation {
  enabled: boolean;
  auto_reply: boolean;
  auto_hide: boolean;
  dry_run: boolean;
  min_confidence: number;
  daily_action_cap: number;
  hourly_action_cap: number;
  use_post_context: boolean;
  use_thread_context: boolean;
  use_prefilter: boolean;
}

function SwitchRow({
  label,
  hint,
  checked,
  disabled,
  busy,
  onChange,
}: {
  label: string;
  hint?: string;
  checked: boolean;
  disabled?: boolean;
  busy?: boolean;
  onChange: (next: boolean) => void;
}) {
  return (
    <div className="flex items-center justify-between gap-4 border-t border-[var(--ui-line)] py-2.5 first:border-0 first:pt-0 last:pb-0">
      <div className="min-w-0">
        <p className="text-[12.5px] font-semibold text-[var(--ui-text)]">{label}</p>
        {hint && (
          <p className="mt-0.5 text-[11px] leading-relaxed text-[var(--ui-ink-2)]">{hint}</p>
        )}
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        aria-label={label}
        disabled={disabled || busy}
        onClick={() => onChange(!checked)}
        className={`relative h-6 w-11 shrink-0 rounded-full transition disabled:opacity-40 ${
          checked ? "bg-[var(--ui-ink)]" : "bg-[var(--ui-line-strong)]"
        } ${FOCUS}`}
      >
        <span
          className={`absolute top-0.5 h-5 w-5 rounded-full bg-white shadow transition-all ${
            checked ? "left-[22px]" : "left-0.5"
          }`}
        />
      </button>
    </div>
  );
}

export default function FacebookSettings({
  pageId,
  pageName,
  channelId,
  onOpenComments,
}: {
  pageId: string;
  pageName: string | null;
  channelId: string | null;
  onOpenComments: () => void;
}) {
  const { locale } = useI18n();
  const copy = COPY[locale === "ar" ? "ar" : "en"] as Copy;
  const [dmEnabled, setDmEnabled] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [auto, setAuto] = useState<CommentAutomation | null>(null);
  const [autoBusy, setAutoBusy] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    apiFetch(`/api/v1/meta/facebook/${encodeURIComponent(pageId)}/automation`).then(
      (data) => {
        if (!cancelled) setAuto(data as CommentAutomation);
      },
      () => {
        /* the card simply renders its switches disabled */
      },
    );
    return () => {
      cancelled = true;
    };
  }, [pageId]);

  const patchAuto = async (patch: Partial<CommentAutomation>, key: string) => {
    setAutoBusy(key);
    setError(null);
    const before = auto;
    if (auto) setAuto({ ...auto, ...patch }); // optimistic; rolled back on failure
    try {
      const saved = await apiFetch(
        `/api/v1/meta/facebook/${encodeURIComponent(pageId)}/automation`,
        { method: "PUT", body: JSON.stringify(patch) },
      );
      setAuto(saved as CommentAutomation);
      setNotice(copy.saved);
      window.setTimeout(() => setNotice(null), 2500);
    } catch (e) {
      setAuto(before);
      setError(e instanceof Error ? e.message : copy.saveFail);
    } finally {
      setAutoBusy(null);
    }
  };

  useEffect(() => {
    if (!channelId) return;
    let cancelled = false;
    apiFetch(`/api/v1/channels/${encodeURIComponent(channelId)}/autoreply`).then(
      (data) => {
        if (!cancelled) setDmEnabled(!!(data as { enabled?: boolean }).enabled);
      },
      (e: unknown) => {
        if (!cancelled) setError(e instanceof Error ? e.message : copy.loadFail);
      },
    );
    return () => {
      cancelled = true;
    };
  }, [channelId, copy.loadFail]);

  const saveDm = async (next: boolean) => {
    if (!channelId || busy) return;
    setBusy(true);
    setError(null);
    const before = dmEnabled;
    setDmEnabled(next); // optimistic; rolled back on failure
    try {
      await apiFetch(`/api/v1/channels/${encodeURIComponent(channelId)}/autoreply`, {
        method: "PUT",
        body: JSON.stringify({ enabled: next }),
      });
      setNotice(copy.saved);
      window.setTimeout(() => setNotice(null), 2500);
    } catch (e) {
      setDmEnabled(before);
      setError(e instanceof Error ? e.message : copy.saveFail);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mx-auto max-w-3xl space-y-4">
      <div>
        <h2 className="text-[15px] font-semibold text-[var(--ui-text)]">{copy.title}</h2>
        <p className="mt-0.5 max-w-2xl text-[12px] leading-relaxed text-[var(--ui-ink-2)]">
          {copy.sub}
        </p>
      </div>

      {notice && (
        <p role="status" className="rounded-[8px] bg-emerald-50 px-3 py-2 text-[12px] font-semibold text-emerald-700 ring-1 ring-emerald-200">
          {notice}
        </p>
      )}
      {error && (
        <p role="alert" className="rounded-[8px] bg-red-50 px-3 py-2 text-[12px] font-semibold text-red-700 ring-1 ring-red-200">
          {error}
        </p>
      )}

      <section className={PANEL}>
        <div className="flex items-baseline justify-between gap-2">
          <h3 className="text-[13px] font-bold text-[var(--ui-text)]">{copy.dms}</h3>
          <span
            className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide ${
              dmEnabled
                ? "bg-emerald-500/10 text-emerald-600"
                : "bg-[var(--ui-sunken)] text-[var(--ui-ink-2)]"
            }`}
          >
            {dmEnabled ? copy.on : copy.off}
          </span>
        </div>
        <p className="mt-0.5 text-[11px] leading-relaxed text-[var(--ui-ink-2)]">
          {copy.dmsHint}
        </p>
        {channelId ? (
          <div className="mt-3 flex items-center justify-between gap-4 border-t border-[var(--ui-line)] pt-3">
            <p className="text-[12.5px] font-semibold text-[var(--ui-text)]">{copy.aiDms}</p>
            <button
              type="button"
              role="switch"
              aria-checked={!!dmEnabled}
              aria-label={copy.aiDms}
              disabled={busy || dmEnabled === null}
              onClick={() => void saveDm(!dmEnabled)}
              className={`relative h-6 w-11 shrink-0 rounded-full transition disabled:opacity-40 ${
                dmEnabled ? "bg-[var(--ui-ink)]" : "bg-[var(--ui-line-strong)]"
              } ${FOCUS}`}
            >
              <span
                className={`absolute top-0.5 h-5 w-5 rounded-full bg-white shadow transition-all ${
                  dmEnabled ? "left-[22px]" : "left-0.5"
                }`}
              />
            </button>
          </div>
        ) : (
          <p className="mt-2 text-[11px] text-[var(--ui-ink-2)]">{copy.noChannel}</p>
        )}
        <p className="mt-2 border-t border-[var(--ui-line)] pt-2 text-[11px] leading-relaxed text-[var(--ui-ink-2)]">
          {copy.window}
        </p>
      </section>

      <section className={PANEL}>
        <div className="flex items-baseline justify-between gap-2">
          <h3 className="text-[13px] font-bold text-[var(--ui-text)]">{copy.comments}</h3>
          <span
            className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide ${
              auto?.enabled
                ? "bg-emerald-500/10 text-emerald-600"
                : "bg-[var(--ui-sunken)] text-[var(--ui-ink-2)]"
            }`}
          >
            {auto?.enabled ? copy.on : copy.off}
          </span>
        </div>
        <p className="mt-0.5 text-[11px] leading-relaxed text-[var(--ui-ink-2)]">
          {copy.commentsHint}
        </p>
        <div className="mt-3">
          <SwitchRow
            label={copy.autopilot}
            checked={!!auto?.enabled}
            disabled={!auto}
            busy={autoBusy === "enabled"}
            onChange={(next) => void patchAuto({ enabled: next }, "enabled")}
          />
          <SwitchRow
            label={copy.reply}
            checked={!!auto?.auto_reply}
            disabled={!auto?.enabled}
            busy={autoBusy === "auto_reply"}
            onChange={(next) => void patchAuto({ auto_reply: next }, "auto_reply")}
          />
          <SwitchRow
            label={copy.hide}
            hint={copy.hideHint}
            checked={!!auto?.auto_hide}
            disabled={!auto?.enabled}
            busy={autoBusy === "auto_hide"}
            onChange={(next) => void patchAuto({ auto_hide: next }, "auto_hide")}
          />
          <SwitchRow
            label={copy.dryRun}
            hint={copy.dryRunHint}
            checked={!!auto?.dry_run}
            disabled={!auto?.enabled}
            busy={autoBusy === "dry_run"}
            onChange={(next) => void patchAuto({ dry_run: next }, "dry_run")}
          />
          <SwitchRow
            label={copy.postContext}
            hint={copy.postContextHint}
            checked={!!auto?.use_post_context}
            disabled={!auto?.enabled}
            busy={autoBusy === "use_post_context"}
            onChange={(next) => void patchAuto({ use_post_context: next }, "use_post_context")}
          />
          <SwitchRow
            label={copy.threadContext}
            hint={copy.threadContextHint}
            checked={!!auto?.use_thread_context}
            disabled={!auto?.enabled}
            busy={autoBusy === "use_thread_context"}
            onChange={(next) => void patchAuto({ use_thread_context: next }, "use_thread_context")}
          />
          <SwitchRow
            label={copy.prefilter}
            hint={copy.prefilterHint}
            checked={!!auto?.use_prefilter}
            disabled={!auto?.enabled}
            busy={autoBusy === "use_prefilter"}
            onChange={(next) => void patchAuto({ use_prefilter: next }, "use_prefilter")}
          />
        </div>
        <button
          type="button"
          onClick={onOpenComments}
          className={`mt-3 rounded-[8px] border border-[var(--ui-line)] px-3 py-1.5 text-[11.5px] font-semibold text-[var(--ui-text)] transition hover:bg-[var(--ui-sunken)] ${FOCUS}`}
        >
          {copy.openComments} →
        </button>
      </section>

      <section className={PANEL}>
        <h3 className="text-[13px] font-bold text-[var(--ui-text)]">{copy.page}</h3>
        <dl className="mt-3 grid gap-x-6 gap-y-3 sm:grid-cols-2">
          <div>
            <dt className="text-[10px] font-bold uppercase tracking-[0.12em] text-[var(--ui-ink-2)]">
              {copy.page}
            </dt>
            <dd className="mt-0.5 text-[13px] text-[var(--ui-text)]">{pageName ?? "—"}</dd>
          </div>
          <div>
            <dt className="text-[10px] font-bold uppercase tracking-[0.12em] text-[var(--ui-ink-2)]">
              {copy.pageId}
            </dt>
            <dd className="mt-0.5 font-sans text-[12px] text-[var(--ui-text)]">{pageId}</dd>
          </div>
        </dl>
      </section>
    </div>
  );
}
