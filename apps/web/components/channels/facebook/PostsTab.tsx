"use client";

import Image from "next/image";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  deleteFacebookComment,
  fetchFacebookComments,
  fetchFacebookPosts,
  fetchFacebookScheduledPosts,
  replyToFacebookComment,
  setFacebookCommentHidden,
  type FacebookPost,
  type InstagramStoredComment,
} from "@/lib/api-meta";
import { Avatar, BubbleIcon, HeartIcon, INK, INK2, timeAgo } from "../instagram/ui";
import VideoPlayer from "@/components/media/VideoPlayer";
import FacebookPostComposer from "./FacebookPostComposer";
import { useI18n } from "@/lib/i18n/I18nProvider";

/*
 * The Page's posts.
 *
 * Deliberately NOT the Instagram layout: a Facebook Page post is mostly text,
 * so the feed is a wide readable list (thumbnail + two-line message + counts)
 * instead of square media tiles, and the detail modal is where a comment
 * becomes actionable (reply, hide, delete) without leaving the post you are
 * looking at. The composer sits on top and a publish bumps the feed.
 */

const PANEL = "ui-panel bg-[var(--ui-surface)] p-6";
const FOCUS =
  "focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-[var(--ui-ink)]";

function Chip({ children }: { children: string }) {
  return (
    <span className="rounded-full border border-[var(--ui-line)] px-2 py-0.5 text-[11px] font-semibold text-[var(--ui-ink-2)]">
      {children}
    </span>
  );
}

function fmtWhen(unix: number | null, locale: string): string {
  if (!unix) return "—";
  return new Date(unix * 1000).toLocaleString(locale === "ar" ? "ar-SA" : "en-US", {
    weekday: "short",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

function Counts({ post, when }: { post: FacebookPost; when: string }) {
  return (
    <span className={`flex flex-wrap items-center gap-x-3 gap-y-1 text-[12px] ${INK2}`}>
      <span className="flex items-center gap-1">
        <HeartIcon className="h-3.5 w-3.5" />
        <span className="tabular-nums">{post.like_count}</span>
      </span>
      <span className="flex items-center gap-1">
        <BubbleIcon className="h-3.5 w-3.5" />
        <span className="tabular-nums">{post.comments_count}</span>
      </span>
      {when && <span className="ms-auto tabular-nums">{when}</span>}
    </span>
  );
}

function PostRow({
  post,
  scheduledAt,
  onOpen,
}: {
  post: FacebookPost;
  scheduledAt: number | null;
  onOpen: () => void;
}) {
  const { t, locale } = useI18n();
  const p = t.channelHub.facebook.posts;
  const img = post.images[0] ?? post.full_picture ?? null;
  return (
    <li>
      <button
        type="button"
        onClick={onOpen}
        className={`flex w-full items-start gap-3 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3 text-start transition hover:border-[var(--ui-ink)]/25 hover:bg-[var(--ui-sunken)] ${FOCUS}`}
      >
        {img ? (
          <span className="relative block h-20 w-20 shrink-0 overflow-hidden rounded-[8px] bg-[var(--ui-sunken)]">
            <Image
              src={img}
              alt=""
              fill
              sizes="80px"
              unoptimized
              className="object-cover"
            />
          </span>
        ) : (
          <span
            aria-hidden
            className="flex h-20 w-20 shrink-0 items-center justify-center rounded-[8px] bg-[var(--ui-sunken)] text-[20px]"
          >
            ✎
          </span>
        )}
        <span className="min-w-0 flex-1">
          <span className={`line-clamp-2 block text-[13px] leading-snug ${INK}`}>
            {post.message || p.noText}
          </span>
          <span className="mt-2 flex flex-wrap items-center gap-2">
            {scheduledAt ? <Chip>{fmtWhen(scheduledAt, locale)}</Chip> : null}
          </span>
          <span className="mt-2 block">
            <Counts post={post} when={timeAgo(post.created_time, locale) || ""} />
          </span>
        </span>
      </button>
    </li>
  );
}

const REPLY_MAX = 2200;

function ModalComment({
  pageId,
  comment,
  onChanged,
}: {
  pageId: string;
  comment: InstagramStoredComment;
  onChanged: () => void;
}) {
  const { t, locale } = useI18n();
  const m = t.channelHub.facebook.comments;
  const [replying, setReplying] = useState(false);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState<null | "hide" | "delete" | "reply">(null);
  const [confirmDel, setConfirmDel] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [hidden, setHidden] = useState(comment.hidden);
  useEffect(() => setHidden(comment.hidden), [comment.hidden]);
  const inbound = comment.direction === "inbound";

  useEffect(() => {
    if (!confirmDel) return;
    const id = window.setTimeout(() => setConfirmDel(false), 4000);
    return () => window.clearTimeout(id);
  }, [confirmDel]);

  const send = async () => {
    const text = draft.trim();
    if (!text || busy) return;
    setBusy("reply");
    setError(null);
    try {
      await replyToFacebookComment(pageId, comment.comment_id!, text);
      setDraft("");
      setReplying(false);
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : m.replyError);
    } finally {
      setBusy(null);
    }
  };

  const toggleHide = async () => {
    if (busy) return;
    setBusy("hide");
    setError(null);
    const before = hidden;
    setHidden(!before); // optimistic; rolled back on failure
    try {
      await setFacebookCommentHidden(pageId, comment.comment_id!, !before);
      onChanged();
    } catch (e) {
      setHidden(before);
      setError(e instanceof Error ? e.message : m.updateError);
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
    setError(null);
    try {
      await deleteFacebookComment(pageId, comment.comment_id!);
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : m.deleteError);
      setConfirmDel(false);
    } finally {
      setBusy(null);
    }
  };

  return (
    <li className="border-b border-[var(--ui-line)] py-2.5 last:border-0">
      <div className="flex items-start gap-2">
        <Avatar name={comment.author_name || "?"} />
        <div className="min-w-0 flex-1">
          <p className="text-[13px] leading-snug">
            <span className={`font-semibold ${INK}`}>
              {comment.author_name || t.channelHub.facebook.userFallback}
            </span>{" "}
            <span className={comment.deleted_at ? `line-through opacity-60 ${INK}` : INK}>
              {comment.content}
            </span>
          </p>
          <p className={`mt-0.5 flex flex-wrap items-center gap-2 text-[11px] ${INK2}`}>
            <span>{timeAgo(comment.platform_timestamp ?? comment.created_at, locale)}</span>
            {hidden && <Chip>{m.hidden}</Chip>}
            {comment.deleted_at && <Chip>{m.deleted}</Chip>}
            {comment.status === "failed" && <Chip>{m.failed}</Chip>}
          </p>
          {error && (
            <p role="alert" className="mt-1 text-[11px] font-semibold text-red-600 dark:text-red-400">
              {error}
            </p>
          )}

          {inbound && comment.comment_id && !comment.deleted_at && (
            <div className="mt-1 flex flex-wrap items-center gap-3 text-[11.5px] font-semibold">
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
                onClick={() => void toggleHide()}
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
                    {busy === "delete" ? m.sending : m.reallyDelete}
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

          {replying && comment.comment_id && (
            <div className="mt-1.5 flex items-start gap-2">
              <textarea
                value={draft}
                onChange={(e) => setDraft(e.target.value.slice(0, REPLY_MAX))}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    void send();
                  }
                  if (e.key === "Escape") setDraft("");
                }}
                rows={2}
                maxLength={REPLY_MAX}
                autoFocus
                aria-label={m.replyAria}
                placeholder={m.replyPh}
                className="min-h-[36px] flex-1 resize-y rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2.5 py-1.5 text-[12.5px] text-[var(--ui-ink)] focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-[var(--ui-ink)]"
              />
              <button
                type="button"
                onClick={() => void send()}
                disabled={busy !== null || !draft.trim()}
                aria-label={m.sendReply}
                className="rounded-[8px] bg-[var(--ui-ink)] px-3 py-1.5 text-[11.5px] font-semibold text-[var(--ui-on-ink)] disabled:opacity-50"
              >
                {busy === "reply" ? m.sending : m.reply}
              </button>
            </div>
          )}
        </div>
      </div>
    </li>
  );
}

function PostModal({
  pageId,
  post,
  onClose,
}: {
  pageId: string;
  post: FacebookPost;
  onClose: () => void;
}) {
  const [comments, setComments] = useState<InstagramStoredComment[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const closeRef = useRef<HTMLButtonElement>(null);
  const { t, locale } = useI18n();
  const p = t.channelHub.facebook.posts;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    closeRef.current?.focus();
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  useEffect(() => {
    let cancelled = false;
    fetchFacebookComments(pageId, { mediaId: post.id }).then(
      (data) => {
        if (!cancelled) {
          setComments(data.comments);
          setError(null);
        }
      },
      (e: unknown) => {
        if (!cancelled) {
          setError(e instanceof Error ? e.message : p.commentsError);
        }
      },
    );
    return () => {
      cancelled = true;
    };
  }, [pageId, post.id, reload, p.commentsError]);

  const images = post.images ?? [];
  const videos = post.videos ?? [];
  const audios = post.audios ?? [];
  const hasMedia =
    images.length > 0 || videos.length > 0 || audios.length > 0 || !!post.full_picture;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
      onClick={onClose}
      role="presentation"
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="fb-post-title"
        className={`max-h-[88vh] w-full overflow-y-auto rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-5 ${
          hasMedia ? "max-w-5xl" : "max-w-lg"
        }`}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3">
          <h3 id="fb-post-title" className={`text-[15px] font-semibold ${INK}`}>
            {p.postTitle}
          </h3>
          <button
            ref={closeRef}
            type="button"
            onClick={onClose}
            aria-label={p.close}
            className={`rounded-[8px] border border-[var(--ui-line)] px-2.5 py-1 text-[12px] font-semibold text-[var(--ui-ink)] ${FOCUS}`}
          >
            {p.close}
          </button>
        </div>

        {/* Desktop: media left, everything actionable right. Mobile keeps the
            single stacked column - the media first, then the text. */}
        <div
          className={
            hasMedia
              ? "mt-4 grid gap-5 sm:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)]"
              : "mt-3"
          }
        >
          {hasMedia && (
            <div className="min-w-0 space-y-2">
              {images.length > 0 && (
                <div className="grid grid-cols-2 gap-2">
                  {images.map((src, i) => (
                    <span
                      key={i}
                      className="block overflow-hidden rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]"
                    >
                      <Image
                        src={src}
                        alt=""
                        width={300}
                        height={300}
                        unoptimized
                        className="h-auto w-full object-cover"
                      />
                    </span>
                  ))}
                </div>
              )}
              {videos.map((src, i) => (
                <VideoPlayer key={`v-${i}`} src={src} poster={post.full_picture} />
              ))}
              {audios.map((src, i) => (
                <audio
                  key={`a-${i}`}
                  src={src}
                  controls
                  preload="metadata"
                  className="w-full"
                />
              ))}
              {images.length === 0 && videos.length === 0 && audios.length === 0 && post.full_picture && (
                // Attachments can be absent while Graph still ships a preview:
                // never show an empty dialog when there is a picture.
                <span className="block overflow-hidden rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]">
                  <Image
                    src={post.full_picture}
                    alt=""
                    width={600}
                    height={400}
                    unoptimized
                    className="h-auto w-full object-cover"
                  />
                </span>
              )}
            </div>
          )}

          <div className="min-w-0 sm:max-h-[68vh] sm:overflow-y-auto sm:pe-1">
            <p className={`whitespace-pre-wrap text-[13px] ${INK}`}>
              {post.message || p.noText}
            </p>

            <div className={`mt-3 flex flex-wrap items-center gap-3 text-[12px] ${INK2}`}>
              <Counts post={post} when={timeAgo(post.created_time, locale) || ""} />
              {post.permalink_url && (
                <a
                  href={post.permalink_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="underline underline-offset-2"
                >
                  {t.channelHub.facebook.openOn}
                </a>
              )}
            </div>

            <div className="mt-4 border-t border-[var(--ui-line)] pt-3">
              <p className={`text-[13px] font-semibold ${INK}`}>{p.commentsTitle}</p>
              <p className={`mt-0.5 text-[12px] ${INK2}`}>{p.commentsBody}</p>
              {error && (
                <p role="alert" className="mt-2 text-[12px] font-semibold text-red-600 dark:text-red-400">
                  {error}
                </p>
              )}
              {comments !== null && comments.length === 0 && (
                <p className={`mt-2 text-[12px] ${INK2}`}>{p.noComments}</p>
              )}
              <ul className="mt-2">
                {(comments ?? []).map((c) => (
                  <ModalComment
                    key={c.id}
                    pageId={pageId}
                    comment={c}
                    onChanged={() => setReload((n) => n + 1)}
                  />
                ))}
              </ul>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}

function Feed({
  pageId,
  reloadKey,
  onOpen,
}: {
  pageId: string;
  reloadKey: number;
  onOpen: (p: FacebookPost) => void;
}) {
  const { t, locale } = useI18n();
  const p = t.channelHub.facebook.posts;
  const [posts, setPosts] = useState<FacebookPost[] | null>(null);
  const [unavailable, setUnavailable] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [scheduled, setScheduled] = useState<Map<string, number>>(new Map());
  const [reload, setReload] = useState(0);

  // Event handlers (retry) own the synchronous reset; the effect's promise
  // callbacks own everything after the await.
  const refresh = useCallback(() => {
    setPosts(null);
    setError(null);
    setReload((n) => n + 1);
  }, []);

  useEffect(() => {
    let cancelled = false;
    fetchFacebookPosts(pageId).then(
      (data) => {
        if (cancelled) return;
        setPosts(data.posts ?? []);
        setUnavailable(data.unavailable || null);
        setError(null);
      },
      (e: unknown) => {
        if (!cancelled) {
          setError(e instanceof Error ? e.message : p.loadError);
        }
      },
    );
    fetchFacebookScheduledPosts(pageId).then(
      (data) => {
        if (cancelled) return;
        const map = new Map<string, number>();
        for (const q of data.posts ?? []) map.set(q.id, q.scheduled_publish_time ?? 0);
        setScheduled(map);
      },
      () => {
        /* Meta refuses scheduled_posts on some Page setups — chips vanish,
           the feed stays. */
      },
    );
    return () => {
      cancelled = true;
    };
  }, [pageId, reloadKey, reload]);

  if (unavailable) {
    return <p className={`text-[13px] ${INK2}`}>{unavailable}</p>;
  }
  if (error && posts === null) {
    return (
      <div role="alert" className="rounded-[8px] border border-[var(--ui-ink)] bg-[var(--ui-sunken)] p-4">
        <p className={`text-[13px] font-bold ${INK}`}>{error}</p>
        <button
          type="button"
          onClick={refresh}
          className="ui-btn mt-3 rounded-lg bg-[var(--ui-surface)] px-4 py-2.5 text-[12px] font-semibold text-[var(--ui-ink)]"
        >
          {t.channelHub.facebook.retry}
        </button>
      </div>
    );
  }
  if (posts === null) {
    return (
      <div className="space-y-2" aria-hidden>
        {Array.from({ length: 4 }).map((_, i) => (
          <div key={i} className="h-[104px] animate-pulse rounded-[8px] bg-[var(--ui-sunken)]" />
        ))}
      </div>
    );
  }
  if (posts.length === 0) {
    return (
      <div className="rounded-[8px] border border-dashed border-[var(--ui-line-strong)] bg-[var(--ui-surface)] p-8 text-center">
        <p className={`text-[14px] font-semibold ${INK}`}>{p.title}</p>
        <p className={`mx-auto mt-1 max-w-sm text-[12px] leading-5 ${INK2}`}>{p.empty}</p>
      </div>
    );
  }

  return (
    <ul className="space-y-2">
      {posts.map((q) => (
        <PostRow
          key={q.id}
          post={q}
          scheduledAt={scheduled.get(q.id) ?? null}
          onOpen={() => onOpen(q)}
        />
      ))}
    </ul>
  );
}

export default function PostsTab({ pageId }: { pageId: string }) {
  const { t } = useI18n();
  const p = t.channelHub.facebook.posts;
  const [version, setVersion] = useState(0);
  const [open, setOpen] = useState<FacebookPost | null>(null);
  return (
    <section className={PANEL}>
      <h3 className={`text-[15px] font-semibold ${INK}`}>{p.title}</h3>
      <p className={`mt-1 text-[12px] ${INK2}`}>{p.body}</p>
      <div className="mt-4 space-y-5">
        <FacebookPostComposer pageId={pageId} onPublished={() => setVersion((v) => v + 1)} />
        <Feed pageId={pageId} reloadKey={version} onOpen={setOpen} />
      </div>
      {open && <PostModal pageId={pageId} post={open} onClose={() => setOpen(null)} />}
    </section>
  );
}
