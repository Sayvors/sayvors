"use client";

import { useEffect, useRef } from "react";
import PlatformMark from "@/components/channels/PlatformMark";
import { type MediaState, type PostMethod, type PublishTarget } from "./types";
import { useI18n } from "@/lib/i18n/I18nProvider";
import type { Dict } from "@/lib/i18n/en";

function fill(s: string, vars: Record<string, string | number>): string {
  return Object.entries(vars).reduce(
    (out, [key, value]) => out.replaceAll(`{${key}}`, String(value)),
    s,
  );
}

type MethodDict = Dict["publish"]["methods"];

/*
 * The final gate before a post leaves the composer. The confirm button
 * calls the real publish endpoint; while the request is in flight the
 * modal stays open and disabled, and a server error stays visible here
 * so nothing is lost behind a closed modal.
 */

export default function ConfirmModal({
  open,
  items,
  media,
  captionLen,
  descriptionLen,
  scheduled,
  removes,
  busy,
  error,
  onConfirm,
  onClose,
  onChangePhoto,
}: {
  open: boolean;
  items: { target: PublishTarget; methods: PostMethod[] }[];
  media: MediaState;
  captionLen: number;
  descriptionLen: number;
  scheduled: string | null;
  removes?: string | null;
  busy: boolean;
  error: string | null;
  onConfirm: () => void;
  onClose: () => void;
  /** Shown under a failed publish: closes the dialog, lands on the media
      step with the file picker open — no stepping back through the wizard. */
  onChangePhoto?: () => void;
}) {
  const closeRef = useRef<HTMLButtonElement>(null);
  const { t, locale } = useI18n();
  const cf = t.publish.confirm;
  const ml = t.publish.methods as MethodDict;
  const dateLocale = locale === "ar" ? "ar-SA-u-nu-latn" : "en-US";
  const fmt = (n: number) => new Intl.NumberFormat(dateLocale).format(n);
  const formatCount = items.reduce((n, i) => n + i.methods.length, 0);
  const destStr = items.length === 1 ? cf.destOne : fill(cf.destN, { n: fmt(items.length) });
  const fmtStr = formatCount === 1 ? cf.fmtOne : fill(cf.fmtN, { n: fmt(formatCount) });

  useEffect(() => {
    if (!open || busy) return;
    closeRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open, busy, onClose]);

  if (!open) return null;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={cf.dialogAria}
      onClick={(e) => {
        if (e.target === e.currentTarget && !busy) onClose();
      }}
      className="fixed inset-0 z-50 flex items-center justify-center bg-[rgba(0,0,0,0.45)] p-4"
    >
      <div className="clay-panel w-full max-w-[420px] p-5">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h2 className="text-[16px] font-bold text-[var(--ui-text)]">{cf.title}</h2>
            <p className="mt-0.5 text-[12px] text-[var(--ui-ink-2)]">
              {scheduled
                ? fill(cf.scheduledSub, { date: new Date(scheduled).toLocaleString(dateLocale, { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) })
                : cf.nowSub}
            </p>
          </div>
          <button
            ref={closeRef}
            type="button"
            onClick={onClose}
            disabled={busy}
            aria-label={cf.closeAria}
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-[15px] font-bold text-[var(--ui-ink-2)] transition hover:bg-[var(--ui-sunken)] hover:text-[var(--ui-text)] disabled:opacity-50 focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-[var(--ui-ink)]"
          >
            ×
          </button>
        </div>

        <div className="mt-3 flex flex-wrap items-center gap-2 rounded-[8px] bg-[var(--ui-sunken)] px-3 py-2.5">
          {media.type && (
            <span className="rounded-full bg-white px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-[var(--ui-text)]">
              {media.type === "video" ? cf.mediaVideo : cf.mediaImage}
            </span>
          )}
          <span className="text-[11px] font-semibold text-[var(--ui-ink-2)]">
            {fill(cf.captionLen, { n: fmt(captionLen), m: fmt(descriptionLen) })}
          </span>
          {removes && (
            <span className="rounded-full bg-white px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-[var(--ui-text)]">
              {fill(cf.removedOn, { date: new Date(removes).toLocaleString(dateLocale) })}
            </span>
          )}
        </div>

        <p className="mt-3 px-1 text-[10px] font-bold uppercase tracking-widest text-[var(--ui-ink-2)]">
          {items.length === 0 ? cf.emptyTitle : `${destStr} · ${fmtStr}`}
        </p>
        <ul className="mt-1.5 space-y-1">
          {items.map(({ target: t, methods }) => (
            <li key={t.id} className="flex items-center gap-2.5 rounded-[8px] border border-[var(--ui-line)] px-3 py-2">
              <PlatformMark platform={t.platform} size={16} />
              <span className="min-w-0 flex-1 truncate text-[13px] font-semibold text-[var(--ui-text)]">{t.name}</span>
              <span className="shrink-0 text-right text-[10px] font-bold uppercase tracking-wide text-[var(--ui-ink-2)]">
                {methods.map((m) => ml[m].label).join(" · ")}
              </span>
            </li>
          ))}
          {items.length === 0 && (
            <li className="px-3 py-2 text-[12px] font-semibold text-[var(--ui-ink-2)]">
              {cf.emptyHint}
            </li>
          )}
        </ul>

        <p aria-live="polite">
          {error && (
            <span role="alert" className="mt-3 block rounded-[8px] border border-red-500/50 bg-red-500/10 px-3 py-2 text-[12px] font-medium text-red-700 dark:text-red-400">
              {error}
              {onChangePhoto && (
                <button
                  type="button"
                  onClick={onChangePhoto}
                  className="mt-2 block rounded-[8px] bg-white px-3 py-1.5 text-[11px] font-bold text-red-700 shadow-[0_8px_16px_-10px_rgba(61,29,110,0.55)] transition duration-200 hover:bg-red-50 active:translate-y-[2px] active:scale-[0.98] focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-[var(--ui-ink)] dark:bg-[var(--ui-surface)] dark:text-red-400"
                >
                  Change photo
                </button>
              )}
            </span>
          )}
          {busy && !error && (
            <span role="status" className="mt-3 block px-1 text-[12px] font-semibold text-[var(--ui-ink-2)]">
              {cf.busyNote}
            </span>
          )}
        </p>

        <div className="mt-4 flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <button
            type="button"
            onClick={onClose}
            disabled={busy}
            className="clay-btn-secondary px-4 py-2 text-[13px] font-semibold disabled:opacity-50 focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-[var(--ui-ink)]"
          >
            {cf.keepEditing}
          </button>
          <button
            type="button"
            onClick={onConfirm}
            disabled={busy || items.length === 0}
            className="clay-btn-primary px-5 py-2.5 text-[13px] font-semibold disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-[var(--ui-ink)]"
          >
            {busy ? cf.publishing : scheduled ? cf.scheduleBtn : cf.publishBtn}
          </button>
        </div>
      </div>
    </div>
  );
}
