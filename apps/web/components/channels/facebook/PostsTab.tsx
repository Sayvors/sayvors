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
import PlatformMark from "@/components/channels/PlatformMark";
import { Chip, EmptyState, ErrorPanel, Section, SkeletonRows } from "./ui";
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
 *
 * Rows end in a chevron: "this opens" is the one thing the row must say that
 * its text cannot, and hover nudges it a pixel rather than animating a
 * shadow.
 */

const FOCUS =
  "focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-[var(--ui-ink)]";

const ROW_ACTION =
  "rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2.5 py-1 text-[11.5px] font-semibold text-[var(--ui-text)] transition hover:bg-[var(--ui-sunken)] disabled:opacity-40";
const ROW_DANGER =
  "rounded-[8px] border border-red-300 bg-[var(--ui-surface)] px-2.5 py-1 text-[11.5px] font-semibold text-red-600 transition hover:bg-red-50 disabled:opacity-40 dark:border-red-500/40 dark:hover:bg-red-500/10";

function fmtWhen(unix: number | null, locale: string): string {
  if (!unix) return "—";
  return new Date(unix * 1000).toLocaleString(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US", {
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
  pageName,
  onOpen,
}: {
  post: FacebookPost;
  scheduledAt: number | null;
  pageName: string | null;
  onOpen: () => void;
}) {
  const { t, locale } = useI18n();
  const p = t.channelHub.facebook.posts;
  const media = post.images ?? [];
  const videos = post.videos ?? [];
  // Compact Pinterest card: the post media first, then just counts + time.
  const lead = media[0] ?? null;
  const videoPoster = !lead && videos.length > 0 ? post.full_picture : null;
  const extra = Math.max(media.length - (lead ? 1 : 0), 0);
  const who = pageName || "Facebook";

  return (
    <li className="mb-4 break-inside-avoid">
      <article className="overflow-hidden rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)]">
        <button
          type="button"
          onClick={onOpen}
          aria-label={p.openPost}
          className={`block w-full text-start ${FOCUS}`}
        >
          {(lead || videoPoster) ? (
            <span className="relative block bg-[var(--ui-sunken)]">
              {/* Natural-height image = Pinterest waterfall (no forced crop). */}
              <Image
                src={(lead ?? videoPoster) as string}
                alt=""
                width={800}
                height={1000}
                sizes="(max-width: 640px) 100vw, (max-width: 1024px) 50vw, 33vw"
                unoptimized
                className="block h-auto w-full"
              />
              {videoPoster && !lead && (
                <span
                  aria-hidden
                  className="absolute inset-0 m-auto flex h-12 w-12 items-center justify-center rounded-full bg-black/60 text-white"
                >
                  <svg viewBox="0 0 24 24" fill="currentColor" className="h-5 w-5">
                    <path d="M8 5.5v13l11-6.5-11-6.5z" />
                  </svg>
                </span>
              )}
              {extra > 0 && (
                <span className="absolute bottom-2 end-2 rounded-[6px] bg-black/65 px-2 py-0.5 text-[11px] font-bold text-white">
                  +{extra}
                </span>
              )}
            </span>
          ) : (
            <span className="flex aspect-[4/5] items-center justify-center bg-[var(--ui-sunken)] px-4 text-center">
              <span className="line-clamp-6 whitespace-pre-wrap text-[13px] leading-relaxed text-[var(--ui-ink-2)]">
                {post.message || "—"}
              </span>
            </span>
          )}

          <span className="block px-3 py-2.5">
            <span className="flex items-center justify-between gap-2 text-[11.5px] text-[var(--ui-ink-2)]">
              <span className="flex items-center gap-3">
                <span className="flex items-center gap-1.5" title="Likes">
                  <HeartIcon className="h-3.5 w-3.5" />
                  <span className="tabular-nums font-semibold text-[var(--ui-text)]">{post.like_count}</span>
                </span>
                <span className="flex items-center gap-1.5" title="Comments">
                  <BubbleIcon className="h-3.5 w-3.5" />
                  <span className="tabular-nums font-semibold text-[var(--ui-text)]">{post.comments_count}</span>
                </span>
              </span>
              <time className="shrink-0 tabular-nums" dateTime={post.created_time ?? undefined}>
                {timeAgo(post.created_time, locale)}
              </time>
            </span>
            <span className="mt-1 block truncate text-[11px] text-[var(--ui-ink-2)]">{who}</span>
          </span>
        </button>
      </article>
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
    <li className="border-b border-[var(--ui-line)] py-3 last:border-0">
      <div className="flex items-start gap-2.5">
        <Avatar name={comment.author_name || "?"} />
        <div className="min-w-0 flex-1">
          <p className="text-[13.5px] leading-relaxed">
            <span className={`font-semibold ${INK}`}>
              {comment.author_name || t.channelHub.facebook.userFallback}
            </span>{" "}
            <span className={comment.deleted_at ? `line-through opacity-60 ${INK}` : INK}>
              {comment.content}
            </span>
          </p>
          <p className={`mt-1 flex flex-wrap items-center gap-2 text-[11.5px] ${INK2}`}>
            <span>{timeAgo(comment.platform_timestamp ?? comment.created_at, locale)}</span>
            {hidden && <Chip>{m.hidden}</Chip>}
            {comment.deleted_at && <Chip>{m.deleted}</Chip>}
            {comment.status === "failed" && <Chip tone="danger">{m.failed}</Chip>}
          </p>
          {error && (
            <p role="alert" className="mt-1 text-[11.5px] font-semibold text-red-600 dark:text-red-400">
              {error}
            </p>
          )}

          {inbound && comment.comment_id && !comment.deleted_at && (
            <div className="mt-2 flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() => setReplying((v) => !v)}
                aria-expanded={replying}
                className={ROW_ACTION}
              >
                {replying ? m.cancel : m.reply}
              </button>
              <button
                type="button"
                onClick={() => void toggleHide()}
                disabled={busy !== null}
                className={ROW_ACTION}
              >
                {hidden ? m.unhide : m.hide}
              </button>
              <button
                type="button"
                onClick={() => void remove()}
                disabled={busy !== null}
                className={ROW_DANGER}
              >
                {busy === "delete" ? m.sending : confirmDel ? m.reallyDelete : m.delete}
              </button>
              {confirmDel && (
                <button
                  type="button"
                  onClick={() => setConfirmDel(false)}
                  className={ROW_ACTION}
                >
                  {m.cancel}
                </button>
              )}
            </div>
          )}

          {replying && comment.comment_id && (
            <div className="mt-2 flex items-start gap-2">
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
                className="min-h-[36px] flex-1 resize-y rounded-[8px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-2.5 py-1.5 text-[12.5px] leading-relaxed text-[var(--ui-text)] focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-[var(--ui-ink)]"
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
          <h3 id="fb-post-title" className={`text-[16px] font-bold ${INK}`}>
            {p.postTitle}
          </h3>
          <button
            ref={closeRef}
            type="button"
            onClick={onClose}
            aria-label={p.close}
            className={`rounded-[8px] border border-[var(--ui-line)] px-2.5 py-1 text-[12px] font-semibold text-[var(--ui-text)] transition hover:bg-[var(--ui-sunken)] ${FOCUS}`}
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
                <VideoPlayer
                  key={`v-${i}`}
                  src={src}
                  poster={post.full_picture}
                  href={post.permalink_url}
                />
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
            <p className={`whitespace-pre-wrap text-[14px] leading-relaxed ${INK}`}>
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
              <p className={`text-[14px] font-bold ${INK}`}>{p.commentsTitle}</p>
              <p className={`mt-1 text-[12.5px] leading-relaxed ${INK2}`}>{p.commentsBody}</p>
              {error && (
                <p role="alert" className="mt-2 text-[12px] font-semibold text-red-600 dark:text-red-400">
                  {error}
                </p>
              )}
              {comments !== null && comments.length === 0 && (
                <p className={`mt-2 text-[12.5px] ${INK2}`}>{p.noComments}</p>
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
  pageName,
  reloadKey,
  onOpen,
}: {
  pageId: string;
  pageName: string | null;
  reloadKey: number;
  onOpen: (p: FacebookPost) => void;
}) {
  const { t } = useI18n();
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
  }, [pageId, reloadKey, reload, p.loadError]);

  if (unavailable) {
    return <p className={`text-[13px] leading-relaxed ${INK2}`}>{unavailable}</p>;
  }
  if (error && posts === null) {
    return <ErrorPanel message={error} onRetry={refresh} retryLabel={t.channelHub.facebook.retry} />;
  }
  if (posts === null) {
    return <SkeletonRows count={4} height="h-[104px]" label={p.loading} />;
  }
  if (posts.length === 0) {
    return <EmptyState title={p.title} body={p.empty} />;
  }

  return (
    <ul className="columns-1 gap-4 sm:columns-2 lg:columns-3 [column-fill:_balance]">
      {posts.map((q) => (
        <PostRow
          key={q.id}
          post={q}
          scheduledAt={scheduled.get(q.id) ?? null}
          pageName={pageName}
          onOpen={() => onOpen(q)}
        />
      ))}
    </ul>
  );
}

export default function PostsTab({
  pageId,
  pageName,
}: {
  pageId: string;
  pageName?: string | null;
}) {
  const { t } = useI18n();
  const p = t.channelHub.facebook.posts;
  const [version, setVersion] = useState(0);
  const [open, setOpen] = useState<FacebookPost | null>(null);
  return (
    <Section title={p.title} description={p.body}>
      <div className="space-y-5">
        <FacebookPostComposer
          pageId={pageId}
          pageName={pageName ?? null}
          onPublished={() => setVersion((v) => v + 1)}
        />
        <Feed
          pageId={pageId}
          pageName={pageName ?? null}
          reloadKey={version}
          onOpen={setOpen}
        />
      </div>
      {open && <PostModal pageId={pageId} post={open} onClose={() => setOpen(null)} />}
    </Section>
  );
}
