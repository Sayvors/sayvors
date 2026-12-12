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
    commentsHint: "AI replies to comments are not automated for Facebook yet. You reply, hide or delete each comment from the Comments tab.",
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
    commentsHint: "الرد التلقائي على تعليقات Facebook غير مفعّل بعد. ترد أو تخفي أو تحذف كل تعليق من تبويب التعليقات.",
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
        <h2 className="text-[15px] font-semibold text-[var(--ui-ink)]">{copy.title}</h2>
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
          <h3 className="text-[13px] font-bold text-[var(--ui-ink)]">{copy.dms}</h3>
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
            <p className="text-[12.5px] font-semibold text-[var(--ui-ink)]">{copy.aiDms}</p>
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
        <h3 className="text-[13px] font-bold text-[var(--ui-ink)]">{copy.comments}</h3>
        <p className="mt-0.5 text-[11px] leading-relaxed text-[var(--ui-ink-2)]">
          {copy.commentsHint}
        </p>
        <button
          type="button"
          onClick={onOpenComments}
          className={`mt-3 rounded-[8px] border border-[var(--ui-line)] px-3 py-1.5 text-[11.5px] font-semibold text-[var(--ui-ink)] transition hover:bg-[var(--ui-sunken)] ${FOCUS}`}
        >
          {copy.openComments} →
        </button>
      </section>

      <section className={PANEL}>
        <h3 className="text-[13px] font-bold text-[var(--ui-ink)]">{copy.page}</h3>
        <dl className="mt-3 grid gap-x-6 gap-y-3 sm:grid-cols-2">
          <div>
            <dt className="text-[10px] font-bold uppercase tracking-[0.12em] text-[var(--ui-ink-2)]">
              {copy.page}
            </dt>
            <dd className="mt-0.5 text-[13px] text-[var(--ui-ink)]">{pageName ?? "—"}</dd>
          </div>
          <div>
            <dt className="text-[10px] font-bold uppercase tracking-[0.12em] text-[var(--ui-ink-2)]">
              {copy.pageId}
            </dt>
            <dd className="mt-0.5 font-mono text-[12px] text-[var(--ui-ink)]">{pageId}</dd>
          </div>
        </dl>
      </section>
    </div>
  );
}
