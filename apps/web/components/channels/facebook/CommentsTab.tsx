"use client";

import Image from "next/image";
import { useCallback, useEffect, useState } from "react";
import {
  deleteFacebookComment,
  fetchFacebookComments,
  fetchFacebookPosts,
  replyToFacebookComment,
  setFacebookCommentHidden,
  type FacebookStoredComment,
} from "@/lib/api-meta";
import { useInboxRealtime } from "@/lib/use-inbox-realtime";
import {
  Avatar,
  INK,
  timeAgo,
} from "../instagram/ui";
import { Chip, EmptyState, ErrorPanel, Section, SkeletonRows, fill } from "./ui";
import { useI18n } from "@/lib/i18n/I18nProvider";

/*
 * The comment inbox for the Page: everything anyone has said on this
 * Page's posts, stored server-side the moment it arrives — with replies,
 * hide and delete done right here. This is Sayvors' core loop for
 * Facebook: people comment on OUR posts, we answer from one place.
 *
 * Rows arrive over the realtime socket too, so a fresh comment appears
 * without touching refresh. A deleted row keeps its place in the thread
 * with a "deleted" marker — history, not a hole. Hidden is Meta's own
 * soft-deletion: invisible in the public feed, visible to its author.
 *
 * Actions are small bordered buttons rather than inline text links: they
 * are findable by shape, big enough to hit on a phone, and they never wrap
 * into the sentence they act on.
 */

const ACTION =
  "rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2.5 py-1 text-[11.5px] font-semibold text-[var(--ui-text)] transition hover:bg-[var(--ui-sunken)] disabled:opacity-40";
const ACTION_DANGER =
  "rounded-[8px] border border-red-300 bg-[var(--ui-surface)] px-2.5 py-1 text-[11.5px] font-semibold text-red-600 transition hover:bg-red-50 disabled:opacity-40 dark:border-red-500/40 dark:hover:bg-red-500/10";

function MediaThumb({
  mediaId,
  thumbs,
}: {
  mediaId: string | null;
  thumbs: Record<string, string | null>;
}) {
  const { t } = useI18n();
  const url = mediaId ? thumbs[mediaId] : undefined;
  if (!mediaId) return null;
  return (
    <span
      title={t.channelHub.facebook.comments.mediaTitle}
      className="relative block h-9 w-9 shrink-0 overflow-hidden rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]"
    >
      {url ? (
        <Image src={url} alt="" fill sizes="36px" unoptimized className="object-cover" />
      ) : null}
    </span>
  );
}

function ReplyBox({
  pageId,
  commentId,
  onSent,
}: {
  pageId: string;
  commentId: string;
  onSent: () => void;
}) {
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { t } = useI18n();
  const g = t.channelHub.facebook.comments;

  const send = async () => {
    const message = draft.trim();
    if (!message || busy) return;
    setBusy(true);
    setError(null);
    try {
      await replyToFacebookComment(pageId, commentId, message);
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
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              void send();
            }
          }}
          rows={2}
          maxLength={5000}
          aria-label={g.replyAria}
          placeholder={g.replyPh}
          className="min-h-[38px] flex-1 resize-y rounded-[8px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-3 py-2 text-[13px] leading-relaxed text-[var(--ui-text)] focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-[var(--ui-ink)]"
        />
        <button
          type="button"
          onClick={() => void send()}
          disabled={busy || !draft.trim()}
          className="rounded-[8px] bg-[var(--ui-ink)] px-3.5 py-2 text-[12px] font-semibold text-[var(--ui-on-ink)] disabled:opacity-50"
        >
          {busy ? g.sending : g.reply}
        </button>
      </div>
      {error && (
        <p role="alert" className="mt-1 text-[12px] font-semibold text-red-600 dark:text-red-400">
          {error}
        </p>
      )}
    </div>
  );
}

function CommentRow({
  c,
  pageId,
  pageName,
  thumbs,
  onChanged,
  child,
}: {
  c: FacebookStoredComment;
  pageId: string;
  pageName: string | null;
  thumbs: Record<string, string | null>;
  onChanged: () => void;
  child?: boolean;
}) {
  const [replying, setReplying] = useState(false);
  const [confirmDel, setConfirmDel] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const { t, locale } = useI18n();
  const m = t.channelHub.facebook.comments;
  const inbound = c.direction === "inbound";
  const who = inbound ? c.author_name || m.userFallback : pageName || m.yourPage;

  const toggleHidden = async () => {
    setActionError(null);
    try {
      await setFacebookCommentHidden(pageId, c.comment_id!, !c.hidden);
      onChanged();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : m.updateError);
    }
  };

  const remove = async () => {
    if (!confirmDel) {
      setConfirmDel(true);
      return;
    }
    setActionError(null);
    try {
      await deleteFacebookComment(pageId, c.comment_id!);
      onChanged();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : m.deleteError);
      setConfirmDel(false);
    }
  };

  return (
    <li
      className={
        child
          ? "border-s-2 border-[var(--ui-line-strong)] py-3 ps-4"
          : "border-b border-[var(--ui-line)] py-3.5 last:border-0"
      }
    >
      <div className="flex items-start gap-3">
        <Avatar name={inbound ? who : pageName || m.you} />
        <div className="min-w-0 flex-1">
          <p className="text-[13.5px] leading-relaxed">
            <span className={`font-semibold ${INK}`}>{who}</span>{" "}
            <span className={c.deleted_at ? `line-through opacity-60 ${INK}` : INK}>
              {c.content}
            </span>
          </p>
          <p className="mt-1.5 flex flex-wrap items-center gap-2 text-[11.5px] text-[var(--ui-ink-2)]">
            <span>{timeAgo(c.platform_timestamp ?? c.created_at, locale) || m.justNow}</span>
            {c.hidden && <Chip>{m.hidden}</Chip>}
            {c.deleted_at && <Chip>{m.deleted}</Chip>}
            {c.status === "failed" && <Chip tone="danger">{m.failed}</Chip>}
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
            <div className="mt-2 flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() => setReplying((v) => !v)}
                aria-expanded={replying}
                className={ACTION}
              >
                {replying ? m.cancel : m.reply}
              </button>
              <button
                type="button"
                onClick={() => void toggleHidden()}
                className={ACTION}
              >
                {c.hidden ? m.unhide : m.hide}
              </button>
              <button
                type="button"
                onClick={() => void remove()}
                className={ACTION_DANGER}
              >
                {confirmDel ? m.reallyDelete : m.delete}
              </button>
            </div>
          )}
          {replying && c.comment_id && (
            <ReplyBox pageId={pageId} commentId={c.comment_id} onSent={onChanged} />
          )}
        </div>
        <MediaThumb mediaId={c.media_id} thumbs={thumbs} />
      </div>
    </li>
  );
}

export default function CommentsTab({
  pageId,
  pageName,
}: {
  pageId: string;
  pageName?: string | null;
}) {
  const [comments, setComments] = useState<FacebookStoredComment[] | null>(null);
  const [thumbs, setThumbs] = useState<Record<string, string | null>>({});
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [reload, setReload] = useState(0);
  const { t, locale } = useI18n();
  const m = t.channelHub.facebook.comments;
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
      fetchFacebookComments(pageId, { refresh: true }),
      fetchFacebookPosts(pageId).catch(() => null),
    ]).then(
      ([inbox, posts]) => {
        if (cancelled) return;
        setComments(inbox.comments);
        const map: Record<string, string | null> = {};
        for (const p of posts?.posts ?? []) {
          if (p.id) map[p.id] = p.images[0] ?? p.full_picture ?? null;
        }
        setThumbs(map);
        setError(null);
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
  }, [pageId, reload, m.loadError]);

  useInboxRealtime((e) => {
    if (e.platform && e.platform !== "facebook") return;
    if (
      e.type === "comment" ||
      e.type === "comment_updated" ||
      e.type === "comment_deleted"
    ) {
      refresh();
    }
  });

  const rows = comments ?? [];

  return (
    <Section
      title={m.title}
      description={m.body}
      action={
        !loading && !error && rows.length > 0 ? (
          <span className="ui-chip gap-1.5 px-2.5 py-1 text-[11.5px] font-semibold text-[var(--ui-text)]">
            <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-emerald-500" />
            {fill(m.stored, { count: fmt(rows.length) })}
          </span>
        ) : undefined
      }
    >
      {loading && comments === null && (
        <SkeletonRows count={4} height="h-16" label={m.loading} />
      )}

      {error && <ErrorPanel message={error} onRetry={refresh} retryLabel={m.retry} />}

      {!loading && !error && rows.length === 0 && (
        <EmptyState title={m.title} body={m.empty} />
      )}

      {!loading && rows.length > 0 && (
        <ul>
          {/* Newest conversation first; a thread reads oldest → newest,
              replies indented under the comment they answer. */}
          {rows
            .filter((c) => !c.parent_comment_id)
            .sort((a, b) => (a.created_at < b.created_at ? 1 : -1))
            .map((top) => {
              const replies = rows.filter((r) => r.parent_comment_id === top.comment_id);
              return (
                <li key={top.id}>
                  <ul>
                    <CommentRow
                      c={top}
                      pageId={pageId}
                      pageName={pageName ?? null}
                      thumbs={thumbs}
                      onChanged={refresh}
                    />
                    {replies.map((r) => (
                      <CommentRow
                        key={r.id}
                        c={r}
                        pageId={pageId}
                        pageName={pageName ?? null}
                        thumbs={thumbs}
                        onChanged={refresh}
                        child
                      />
                    ))}
                  </ul>
                </li>
              );
            })}
        </ul>
      )}
    </Section>
  );
}
