"use client";

import Image from "next/image";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  deleteInstagramComment,
  fetchInstagramComments,
  fetchInstagramPosts,
  replyToInstagramComment,
  setInstagramCommentHidden,
  type InstagramStoredComment,
} from "@/lib/api-meta";
import { apiFetch } from "@/lib/api-rag";
import { useInboxRealtime } from "@/lib/use-inbox-realtime";
import { Avatar, Chip, INK, INK2, timeAgo } from "./ui";
import { useI18n } from "@/lib/i18n/I18nProvider";

/**
 * The comment inbox: everything anyone said on this account's posts, with
 * replies, hide and delete done right here.
 *
 * Queue behaviour, in order of what an operator needs:
 * - filters (needs reply / hidden) so 500 stored comments still answer
 *   "what needs me now?";
 * - optimistic hide with rollback, because a full refetch per tap makes the
 *   list feel broken;
 * - a two-step delete with an explicit Cancel and an auto-reset, never a
 *   button that stays armed forever;
 * - per-action busy state so nothing double-fires.
 */

function fill(s: string, vars: Record<string, string | number>): string {
  return Object.entries(vars).reduce(
    (out, [key, value]) => out.replaceAll(`{${key}}`, String(value)),
    s,
  );
}

function MediaThumb({ mediaId, thumbs }: { mediaId: string | null; thumbs: Record<string, string | null> }) {
  const { t } = useI18n();
  const url = mediaId ? thumbs[mediaId] : undefined;
  if (!mediaId) return null;
  return (
    <span
      title={t.channelHub.instagram.comments.mediaTitle}
      className="relative block h-8 w-8 shrink-0 overflow-hidden rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]"
    >
      {url ? (
        <Image src={url} alt="" fill sizes="32px" unoptimized className="object-cover" />
      ) : null}
    </span>
  );
}

const REPLY_MAX = 2200;

function ReplyBox({
  igId,
  commentId,
  authorLabel,
  onSent,
}: {
  igId: string;
  commentId: string;
  authorLabel: string;
  onSent: () => void;
}) {
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { t } = useI18n();
  const g = t.channelHub.instagram.comments;

  const send = async () => {
    const message = draft.trim();
    if (!message || busy) return;
    setBusy(true);
    setError(null);
    try {
      await replyToInstagramComment(igId, commentId, message);
      setDraft("");
      onSent();
    } catch (e) {
      setError(e instanceof Error ? e.message : g.replyError);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mt-2">
      <div className="flex items-start gap-2">
        <textarea
          value={draft}
          onChange={(e) => setDraft(e.target.value.slice(0, REPLY_MAX))}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              void send();
            }
            if (e.key === "Escape") {
              setDraft("");
              setError(null);
            }
          }}
          rows={2}
          maxLength={REPLY_MAX}
          aria-label={fill(g.replyAria, { name: authorLabel })}
          placeholder={g.replyPh}
          autoFocus
          className="min-h-[38px] flex-1 resize-y rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 py-2 text-[13px] text-[var(--ui-text)] focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-[var(--ui-ink)]"
        />
        <button
          type="button"
          onClick={() => void send()}
          disabled={busy || !draft.trim()}
          aria-label={g.sendReply}
          className="rounded-[8px] bg-[var(--ui-ink)] px-3 py-2 text-[12px] font-semibold text-[var(--ui-on-ink)] transition disabled:opacity-50"
        >
          {busy ? g.sending : g.reply}
        </button>
      </div>
      <div className="mt-1 flex items-center justify-between gap-2 text-[11px] text-[var(--ui-ink-2)]">
        <span aria-live="polite">
          {error ? (
            <span role="alert" className="font-semibold text-red-600 dark:text-red-400">
              {error}
            </span>
          ) : (
            "Enter sends · Shift+Enter adds a line · Esc clears"
          )}
        </span>
        <span className="tabular-nums">
          {draft.length}/{REPLY_MAX}
        </span>
      </div>
    </div>
  );
}

function CommentRow({
  c,
  igId,
  accountUsername,
  thumbs,
  onChanged,
  child,
}: {
  c: InstagramStoredComment;
  igId: string;
  accountUsername: string | null;
  thumbs: Record<string, string | null>;
  onChanged: () => void;
  child?: boolean;
}) {
  const [replying, setReplying] = useState(false);
  const [confirmDel, setConfirmDel] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busy, setBusy] = useState<null | "hide" | "delete">(null);
  // Optimistic hide: the list refetches only after the server agrees, so a
  // tap must show its effect immediately (and roll back on failure).
  const [hidden, setHidden] = useState(c.hidden);
  useEffect(() => setHidden(c.hidden), [c.hidden]);
  const { t, locale } = useI18n();
  const m = t.channelHub.instagram.comments;
  const inbound = c.direction === "inbound";
  const who = inbound
    ? c.author_name
      ? `@${c.author_name}`
      : m.userFallback
    : accountUsername
      ? `@${accountUsername}`
      : m.you;

  // A delete confirmation that stays armed forever is a trap: reset it.
  useEffect(() => {
    if (!confirmDel) return;
    const id = window.setTimeout(() => setConfirmDel(false), 4000);
    return () => window.clearTimeout(id);
  }, [confirmDel]);

  const toggleHidden = async () => {
    if (busy) return;
    setBusy("hide");
    setActionError(null);
    const before = hidden;
    setHidden(!before);
    try {
      await setInstagramCommentHidden(igId, c.comment_id!, !before);
      onChanged();
    } catch (e) {
      setHidden(before);
      setActionError(e instanceof Error ? e.message : m.updateError);
    } finally {
      setBusy(null);
    }
  };

  const remove = async () => {
    if (busy) return;
    if (!confirmDel) {
      setConfirmDel(true);
      return;
    }
    setBusy("delete");
    setActionError(null);
    try {
      await deleteInstagramComment(igId, c.comment_id!);
      onChanged();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : m.deleteError);
      setConfirmDel(false);
    } finally {
      setBusy(null);
    }
  };

  return (
    <li
      className={
        child
          ? "border-s-2 border-[var(--ui-line)] py-2 ps-4"
          : "border-b border-[var(--ui-line)] py-3 last:border-0"
      }
    >
      <div className="flex items-start gap-3">
        <Avatar name={inbound ? who : accountUsername || m.you} />
        <div className="min-w-0 flex-1">
          <p className="text-[13px] leading-snug">
            <span className={`font-semibold ${INK}`}>{who}</span>{" "}
            <span className={c.deleted_at ? `line-through opacity-60 ${INK}` : INK}>
              {c.content}
            </span>
          </p>
          <p className={`mt-1 flex flex-wrap items-center gap-2 text-[12px] ${INK2}`}>
            <span>{timeAgo(c.platform_timestamp ?? c.created_at, locale) || m.justNow}</span>
            {hidden && <Chip>{m.hidden}</Chip>}
            {c.deleted_at && <Chip>{m.deleted}</Chip>}
            {c.status === "failed" && <Chip>{m.failed}</Chip>}
            {!inbound && c.status === "sent" && <Chip>{m.youChip}</Chip>}
          </p>
          {c.status === "failed" && c.error && (
            <p className="mt-1 text-[12px] text-red-600 dark:text-red-400">{m.refused}</p>
          )}
          {actionError && (
            <p role="alert" className="mt-1 text-[12px] font-semibold text-red-600 dark:text-red-400">
              {actionError}
            </p>
          )}

          {inbound && c.comment_id && !c.deleted_at && (
            <div className="mt-1.5 flex flex-wrap items-center gap-3 text-[12px] font-semibold">
              <button
                type="button"
                onClick={() => setReplying((v) => !v)}
                aria-expanded={replying}
                className={`${INK} underline-offset-2 hover:underline`}
              >
                {replying ? m.cancel : m.reply}
              </button>
              <button
                type="button"
                onClick={() => void toggleHidden()}
                disabled={busy !== null}
                className={`${INK2} underline-offset-2 hover:underline disabled:opacity-40`}
              >
                {hidden ? m.unhide : m.hide}
              </button>
              {confirmDel ? (
                <>
                  <button
                    type="button"
                    onClick={() => void remove()}
                    disabled={busy !== null}
                    className="text-red-600 underline-offset-2 hover:underline disabled:opacity-40 dark:text-red-400"
                  >
                    {busy === "delete" ? m.deleting ?? m.reallyDelete : m.reallyDelete}
                  </button>
                  <button
                    type="button"
                    onClick={() => setConfirmDel(false)}
                    className={`${INK2} underline-offset-2 hover:underline`}
                  >
                    {m.cancel}
                  </button>
                </>
              ) : (
                <button
                  type="button"
                  onClick={() => void remove()}
                  disabled={busy !== null}
                  className="text-red-600 underline-offset-2 hover:underline disabled:opacity-40 dark:text-red-400"
                >
                  {m.delete}
                </button>
              )}
            </div>
          )}
          {replying && c.comment_id && (
            <ReplyBox
              igId={igId}
              commentId={c.comment_id}
              authorLabel={who}
              onSent={() => {
                setReplying(false);
                onChanged();
              }}
            />
          )}
        </div>
        <MediaThumb mediaId={c.media_id} thumbs={thumbs} />
      </div>
    </li>
  );
}

type Filter = "all" | "needs_reply" | "hidden" | "positive" | "negative" | "question";

interface CommentSummary {
  total: number;
  needs_reply: number;
  sentiment: {
    positive: number;
    neutral: number;
    negative: number;
    unknown: number;
    positive_pct: number | null;
    negative_pct: number | null;
  };
  top_words: { word: string; count: number }[];
  top_questions: { text: string; count: number }[];
}

const QUESTION_RE = /[?\u061f]|\b(how|what|where|when|which|why|can|could|do|does|is|are)\b|\b(هل|كم|وين|أين|اين|متى|ليش|كيف|بكم)\b/i;

export default function CommentsTab({
  igId,
  accountUsername,
}: {
  igId: string;
  accountUsername?: string | null;
}) {
  const [comments, setComments] = useState<InstagramStoredComment[] | null>(null);
  const [summary, setSummary] = useState<CommentSummary | null>(null);
  const [thumbs, setThumbs] = useState<Record<string, string | null>>({});
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [reload, setReload] = useState(0);
  const [filter, setFilter] = useState<Filter>("all");
  const { t, locale } = useI18n();
  const m = t.channelHub.instagram.comments;
  const fmt = (n: number) =>
    new Intl.NumberFormat(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US").format(n);

  // Event handlers (retry, realtime socket) own the synchronous reset; the
  // effect's promise callbacks own everything after the await.
  const refresh = useCallback(() => {
    setLoading(true);
    setError(null);
    setReload((n) => n + 1);
  }, []);

  useEffect(() => {
    let cancelled = false;
    Promise.all([
      fetchInstagramComments(igId, { refresh: true }),
      fetchInstagramPosts(igId).catch(() => null),
      apiFetch(
        `/api/v1/meta/instagram/${encodeURIComponent(igId)}/comments/summary?days=30`,
      ).catch(() => null),
    ]).then(
      ([inbox, posts, insights]) => {
        if (cancelled) return;
        setComments(inbox.comments);
        setSummary((insights as CommentSummary | null) ?? null);
        const map: Record<string, string | null> = {};
        for (const p of posts?.posts ?? []) {
          if (p.id) map[p.id] = p.thumbnail_url ?? p.media_url ?? null;
        }
        setThumbs(map);
        setLoading(false);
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
  }, [igId, reload, m.loadError]);

  useInboxRealtime((e) => {
    if (e.platform && e.platform !== "instagram") return;
    if (
      e.type === "comment" ||
      e.type === "comment_updated" ||
      e.type === "comment_deleted"
    ) {
      refresh();
    }
  });

  const rows = comments ?? [];
  // "Needs reply" = an inbound comment with no outbound answer under it.
  const answeredParents = useMemo(
    () =>
      new Set(
        rows
          .filter((c) => c.direction === "outbound" && c.parent_comment_id)
          .map((c) => c.parent_comment_id as string),
      ),
    [rows],
  );
  const counts = useMemo(() => {
    const needs = rows.filter(
      (c) =>
        c.direction === "inbound" &&
        !c.deleted_at &&
        !c.hidden &&
        !answeredParents.has(c.comment_id ?? ""),
    ).length;
    return {
      all: rows.length,
      needs_reply: needs,
      hidden: rows.filter((c) => c.hidden).length,
      positive: rows.filter((c) => c.sentiment === "positive").length,
      negative: rows.filter((c) => c.sentiment === "negative").length,
      question: rows.filter((c) => QUESTION_RE.test(c.content || "")).length,
    };
  }, [rows, answeredParents]);
  const visible = useMemo(() => {
    if (filter === "hidden") return rows.filter((c) => c.hidden);
    if (filter === "positive") return rows.filter((c) => c.sentiment === "positive");
    if (filter === "negative") return rows.filter((c) => c.sentiment === "negative");
    if (filter === "question") return rows.filter((c) => QUESTION_RE.test(c.content || ""));
    if (filter === "needs_reply") {
      return rows.filter(
        (c) =>
          c.direction === "inbound" &&
          !c.deleted_at &&
          !c.hidden &&
          !answeredParents.has(c.comment_id ?? ""),
      );
    }
    return rows;
  }, [rows, filter, answeredParents]);

  if (loading && comments === null) {
    return (
      <div className="space-y-3" aria-hidden>
        {Array.from({ length: 4 }).map((_, i) => (
          <div key={i} className="h-14 animate-pulse rounded-[8px] bg-[var(--ui-sunken)]" />
        ))}
      </div>
    );
  }

  if (error && comments === null) {
    return (
      <div role="alert" className="rounded-[8px] border border-[var(--ui-ink)] bg-[var(--ui-sunken)] p-4">
        <p className={`text-[13px] font-bold ${INK}`}>{error}</p>
        <button
          type="button"
          onClick={refresh}
          className="ui-btn mt-3 rounded-lg bg-[var(--ui-surface)] px-4 py-2.5 text-[12px] font-semibold text-[var(--ui-text)]"
        >
          {m.retry}
        </button>
      </div>
    );
  }

  if (rows.length === 0) {
    return (
      <div className="rounded-[8px] border border-dashed border-[var(--ui-line-strong)] bg-[var(--ui-surface)] p-8 text-center">
        <p className={`text-[14px] font-semibold ${INK}`}>{m.title}</p>
        <p className={`mx-auto mt-1 max-w-sm text-[12px] leading-5 ${INK2}`}>{m.empty}</p>
      </div>
    );
  }

  // Newest conversation first; a thread reads oldest → newest, replies
  // indented under the comment they answer.
  const tops = visible
    .filter((c) => !c.parent_comment_id)
    .sort((a, b) => (a.created_at < b.created_at ? 1 : -1));
  const byParent = new Map<string, InstagramStoredComment[]>();
  for (const c of visible) {
    if (!c.parent_comment_id) continue;
    const list = byParent.get(c.parent_comment_id) ?? [];
    list.push(c);
    byParent.set(c.parent_comment_id, list);
  }

  const filters: { key: Filter; label: string }[] = [
    { key: "all", label: m.filterAll },
    { key: "needs_reply", label: m.filterNeedsReply },
    { key: "positive", label: m.filterPositive },
    { key: "negative", label: m.filterNegative },
    { key: "question", label: m.filterQuestion },
    { key: "hidden", label: m.filterHidden },
  ];

  // The 30-day strip: sentiment split, the words people use most and the
  // questions they keep asking. Each part hides itself when empty.
  const sent = summary?.sentiment;
  const judged = sent ? sent.positive + sent.neutral + sent.negative : 0;
  const summaryStrip = summary && summary.total > 0 && (
    <div className="mb-3 space-y-2.5 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3">
      <div className="flex flex-wrap items-center gap-2 text-[11px] font-semibold text-[var(--ui-ink-2)]">
        <span className="text-[var(--ui-text)]">
          {fill(m.last30, { count: fmt(summary.total) })}
        </span>
        {summary.needs_reply > 0 && (
          <span className="rounded-full bg-amber-500/10 px-2 py-0.5 text-amber-700 dark:text-amber-400">
            {fill(m.needsReplyN, { count: fmt(summary.needs_reply) })}
          </span>
        )}
      </div>

      {sent && judged > 0 && (
        <div>
          <div
            className="flex h-2 overflow-hidden rounded-full bg-[var(--ui-sunken)]"
            role="img"
            aria-label={fill(m.sentimentAria, {
              pos: fmt(sent.positive), neg: fmt(sent.negative), neu: fmt(sent.neutral),
            })}
          >
            {sent.positive > 0 && <span className="h-full bg-emerald-500" style={{ width: `${(sent.positive / judged) * 100}%` }} />}
            {sent.neutral > 0 && <span className="h-full bg-amber-400" style={{ width: `${(sent.neutral / judged) * 100}%` }} />}
            {sent.negative > 0 && <span className="h-full bg-red-500" style={{ width: `${(sent.negative / judged) * 100}%` }} />}
          </div>
          <p className="mt-1 flex flex-wrap gap-x-3 text-[10.5px] text-[var(--ui-ink-2)]">
            <span className="text-emerald-600">● {fmt(sent.positive)} {m.sentPositive}</span>
            <span className="text-amber-600">● {fmt(sent.neutral)} {m.sentNeutral}</span>
            <span className="text-red-600">● {fmt(sent.negative)} {m.sentNegative}</span>
            {sent.unknown > 0 && <span>● {fmt(sent.unknown)} {m.sentUnknown}</span>}
          </p>
        </div>
      )}

      {(summary.top_words ?? []).length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-[10px] font-bold uppercase tracking-[0.1em] text-[var(--ui-ink-2)]">
            {m.topWords}
          </span>
          {summary.top_words.slice(0, 8).map((w) => (
            <span key={w.word} className="rounded-full bg-[var(--ui-sunken)] px-2 py-0.5 text-[10.5px] font-semibold text-[var(--ui-text)]">
              {w.word} <span className="tabular-nums opacity-60">{fmt(w.count)}</span>
            </span>
          ))}
        </div>
      )}

      {(summary.top_questions ?? []).length > 0 && (
        <div>
          <p className="text-[10px] font-bold uppercase tracking-[0.1em] text-[var(--ui-ink-2)]">
            {m.topQuestions}
          </p>
          <ul className="mt-1 space-y-0.5">
            {summary.top_questions.slice(0, 3).map((q) => (
              <li key={q.text} className="flex gap-2 text-[11.5px] text-[var(--ui-text)]">
                <span className="tabular-nums text-[var(--ui-ink-2)]">{fmt(q.count)}×</span>
                <span className="truncate">{q.text}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );

  return (
    <section>
      <div className="flex flex-wrap items-baseline justify-between gap-2 pb-3">
        <h3 className={`text-[15px] font-semibold ${INK}`}>{m.title}</h3>
        <span className={`text-[12px] ${INK2}`}>
          {fill(m.stored, { count: fmt(rows.length) })}
        </span>
      </div>

      {summaryStrip}

      <div className="flex flex-wrap gap-1.5 pb-3" role="group" aria-label={m.title}>
        {filters.map((f) => (
          <button
            key={f.key}
            type="button"
            onClick={() => setFilter(f.key)}
            aria-pressed={filter === f.key}
            className={`rounded-full px-3 py-1 text-[11px] font-semibold transition ${
              filter === f.key
                ? "bg-[var(--ui-ink)] text-[var(--ui-on-ink)]"
                : "border border-[var(--ui-line)] text-[var(--ui-ink-2)] hover:bg-[var(--ui-sunken)]"
            }`}
          >
            {f.label} <span className="tabular-nums opacity-70">{counts[f.key]}</span>
          </button>
        ))}
      </div>

      {visible.length === 0 ? (
        <p className={`rounded-[8px] bg-[var(--ui-sunken)] px-3 py-4 text-center text-[12px] ${INK2}`}>
          {m.filterEmpty ?? m.empty}
        </p>
      ) : (
        <ul>
          {tops.map((c) => (
            <li key={c.id}>
              <ul>
                <CommentRow
                  c={c}
                  igId={igId}
                  accountUsername={accountUsername ?? null}
                  thumbs={thumbs}
                  onChanged={refresh}
                />
                {(byParent.get(c.comment_id ?? "") ?? []).map((r) => (
                  <CommentRow
                    key={r.id}
                    c={r}
                    igId={igId}
                    accountUsername={accountUsername ?? null}
                    thumbs={thumbs}
                    onChanged={refresh}
                    child
                  />
                ))}
              </ul>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
