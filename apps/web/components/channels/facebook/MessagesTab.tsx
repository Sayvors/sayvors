"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { apiFetch } from "@/lib/api-rag";
import { EmptyState, ErrorPanel, INK2, Section, SkeletonRows, fill } from "./ui";
import { useI18n } from "@/lib/i18n/I18nProvider";

/*
 * Messenger conversations with the Page, from our own inbox. Facebook
 * threads deep-link into the unified inbox like every other platform —
 * sending stays there, not here.
 *
 * Rows are cards, not a divider list: name, snippet, age and the one
 * action sit in a bordered tile with a real hit target, which scans far
 * faster than four bare text lines. Unread keeps its count chip.
 */

/* Mirrors the API's InboxThread schema (channels/schemas.py). */
type Thread = {
  key: string;
  channel_id: string;
  platform?: string | null;
  display_name?: string | null;
  last_message?: string | null;
  last_message_at?: string | null;
  unread?: number;
};

export default function MessagesTab() {
  const { t, locale } = useI18n();
  const m = t.channelHub.facebook.messages;
  const dateLocale = locale === "ar" ? "ar-SA-u-nu-latn" : "en-US";
  const fmt = (n: number) => new Intl.NumberFormat(dateLocale).format(n);
  const [data, setData] = useState<{ threads?: Thread[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [reload, setReload] = useState(0);

  // The retry button owns the synchronous reset; the effect's promise
  // callbacks own everything after the await.
  const refresh = useCallback(() => {
    setLoading(true);
    setError(null);
    setReload((n) => n + 1);
  }, []);

  useEffect(() => {
    let cancelled = false;
    // No synchronous setState here: the promise callbacks below own every
    // state change, so mounting never cascades a render.
    apiFetch("/api/v1/inbox/threads?limit=100").then(
      (d) => {
        if (!cancelled) {
          setData(d as { threads?: Thread[] });
          setError(null);
          setLoading(false);
        }
      },
      (e: unknown) => {
        if (!cancelled) {
          setError(e instanceof Error ? e.message : m.loadError);
          setLoading(false);
        }
      },
    );
    return () => {
      cancelled = true;
    };
  }, [m.loadError, reload]);

  const threads = (data?.threads ?? []).filter((th) => th.platform === "facebook");

  return (
    <Section
      title={m.title}
      description={m.body}
      action={
        !loading && !error && threads.length > 0 ? (
          <span className="ui-chip px-2.5 py-1 text-[11.5px] font-semibold text-[var(--ui-text)]">
            {fill(m.conversations, { count: fmt(threads.length) })}
          </span>
        ) : undefined
      }
    >
      {loading && <SkeletonRows count={4} label={m.loading} />}

      {!loading && error && (
        <ErrorPanel message={error} onRetry={refresh} retryLabel={t.channelHub.facebook.retry} />
      )}

      {!loading && !error && threads.length === 0 && (
        <EmptyState title={m.title} body={m.empty} />
      )}

      {!loading && !error && threads.length > 0 && (
        <ul className="space-y-2">
          {threads.map((th) => (
            <li
              key={th.key}
              className="flex flex-wrap items-center gap-3 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3 transition hover:border-[var(--ui-line-strong)] hover:bg-[var(--ui-sunken)]"
            >
              <span
                aria-hidden
                className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-[var(--ui-sunken)] text-[13px] font-bold text-[var(--ui-text)]"
              >
                {(th.display_name || m.userFallback).charAt(0).toUpperCase()}
              </span>

              <div className="min-w-[10rem] flex-1">
                <p className="flex flex-wrap items-center gap-2 text-[13.5px] font-semibold text-[var(--ui-text)]">
                  {th.display_name || m.userFallback}
                  {!!th.unread && th.unread > 0 && (
                    <span className="rounded-[8px] bg-[var(--ui-ink)] px-2 py-0.5 text-[11px] font-bold text-[var(--ui-on-ink)]">
                      {fill(m.newN, { count: fmt(th.unread) })}
                    </span>
                  )}
                </p>
                <p className={`mt-0.5 line-clamp-1 text-[12.5px] leading-relaxed ${INK2}`}>
                  {th.last_message || "—"}
                </p>
              </div>

              {th.last_message_at && (
                <time
                  dateTime={th.last_message_at}
                  className={`shrink-0 text-[11.5px] tabular-nums ${INK2}`}
                >
                  {new Date(th.last_message_at).toLocaleDateString(dateLocale, {
                    month: "short",
                    day: "numeric",
                  })}
                </time>
              )}

              {/* In-dashboard route: same-tab Link, not a new tab. */}
              <Link
                href={`/dashboard/channels/inbox?channel=${encodeURIComponent(th.channel_id)}&key=${encodeURIComponent(th.key)}`}
                className="ui-btn shrink-0 bg-[var(--ui-surface)] px-3.5 py-2 text-[12px] font-semibold text-[var(--ui-text)]"
              >
                {m.open}
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
}
