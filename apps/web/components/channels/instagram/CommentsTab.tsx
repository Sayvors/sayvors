"use client";

import Image from "next/image";
import { useCallback, useEffect, useState } from "react";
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
import { Avatar, INK, INK2, timeAgo } from "./ui";
import { useI18n } from "@/lib/i18n/I18nProvider";

function fill(s: string, vars: Record<string, string | number>): string {
  return Object.entries(vars).reduce(
    (out, [key, value]) => out.replaceAll(`{${key}}`, String(value)),
    s,
  );
}

interface IgAutomation {
  enabled: boolean;
  auto_reply: boolean;
  auto_hide: boolean;
  dry_run: boolean;
  min_confidence: number;
  daily_action_cap: number;
}

/**
 * Autopilot controls for this IG account's comments. Replies when the AI is
 * confident it helps; hides only spam/abuse (never criticism); escalates the
 * rest to a human. Also switched globally from Auto Pilot in the profile menu.
 */
function AutopilotCard({ igId }: { igId: string }) {
  const [settings, setSettings] = useState<IgAutomation | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    let cancelled = false;
    apiFetch(`/api/v1/meta/instagram/${encodeURIComponent(igId)}/automation`)
      .then((s) => {
        if (!cancelled) setSettings(s as IgAutomation);
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : "Could not load Autopilot");
      });
    return () => {
      cancelled = true;
    };
  }, [igId]);

  const patch = async (body: Partial<IgAutomation>) => {
    setBusy(true);
    setError(null);
    try {
      const next = await apiFetch(
        `/api/v1/meta/instagram/${encodeURIComponent(igId)}/automation`,
        { method: "PUT", body: JSON.stringify(body) },
      );
      setSettings(next as IgAutomation);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save Autopilot");
    } finally {
      setBusy(false);
    }
  };

  const rows: { key: keyof IgAutomation; label: string; hint: string }[] = [
    { key: "enabled", label: "Autopilot", hint: "Let the AI act on new comments automatically." },
    { key: "auto_reply", label: "Reply to comments", hint: "Post a public reply when the AI is confident it helps." },
    { key: "auto_hide", label: "Hide spam", hint: "Only spam and abuse. Criticism is never hidden." },
    { key: "dry_run", label: "Dry run", hint: "Record what the AI would do without acting." },
  ];

  return (
    <div className="mb-4 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="flex w-full items-center justify-between gap-3 text-start"
      >
        <span className="flex items-center gap-2">
          <span className="text-[13px] font-semibold text-[var(--ui-ink)]">Autopilot</span>
          <span
            className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide ${
              settings?.enabled
                ? "bg-emerald-500/10 text-emerald-600"
                : "bg-[var(--ui-sunken)] text-[var(--ui-ink-2)]"
            }`}
          >
            {settings?.enabled ? "On" : "Off"}
          </span>
        </span>
        <span className="text-[11px] text-[var(--ui-ink-2)]">{open ? "Hide" : "Configure"}</span>
      </button>
      {open && (
        <div className="mt-2 border-t border-[var(--ui-line)] pt-2">
          {error && (
            <p role="alert" className="mb-2 text-[12px] font-semibold text-red-600">{error}</p>
          )}
          {rows.map((r) => {
            const checked = !!settings?.[r.key];
            const disabled = busy || !settings || (r.key !== "enabled" && !settings.enabled);
            return (
              <div key={r.key} className="flex items-center justify-between gap-3 py-1.5">
                <div className="min-w-0">
                  <p className="text-[12px] font-semibold text-[var(--ui-ink)]">{r.label}</p>
                  <p className="text-[11px] text-[var(--ui-ink-2)]">{r.hint}</p>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={checked}
                  aria-label={r.label}
                  disabled={disabled}
                  onClick={() => void patch({ [r.key]: !checked })}
                  className={`relative h-6 w-11 shrink-0 rounded-full transition disabled:opacity-40 ${
                    checked ? "bg-[var(--ui-ink)]" : "bg-[var(--ui-line-strong)]"
                  }`}
                >
                  <span
                    className={`absolute top-0.5 h-5 w-5 rounded-full bg-white shadow transition-all ${
                      checked ? "left-[22px]" : "left-0.5"
                    }`}
                  />
                </button>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

/*
 * The comment inbox: everything anyone has said on this account's posts,
 * stored server-side the moment it arrives — with replies, hide and
 * delete done right here. This is Sayvors' core loop for Instagram:
 * people comment on OUR videos, we answer from one place.
 *
 * Rows arrive over the realtime socket too, so a fresh comment appears
 * without touching refresh. A deleted row keeps its place in the thread
 * with a "deleted" marker — history, not a hole. Hidden is Meta's own
 * soft-deletion: invisible in the public feed, visible to its author.
 */

function Chip({ children }: { children: string }) {
  return (
    <span className="rounded-full border border-[var(--ui-line)] px-2 py-0.5 text-[11px] font-semibold text-[var(--ui-ink-2)]">
      {children}
    </span>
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

function ReplyBox({
  igId,
  commentId,
  onSent,
}: {
  igId: string;
  commentId: string;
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
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              void send();
            }
          }}
          rows={2}
          maxLength={2200}
          aria-label={g.replyAria}
          placeholder={g.replyPh}
          className="min-h-[38px] flex-1 resize-y rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 py-2 text-[13px] text-[var(--ui-ink)] focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-[var(--ui-ink)]"
        />
        <button
          type="button"
          onClick={() => void send()}
          disabled={busy || !draft.trim()}
          className="rounded-[8px] bg-[var(--ui-ink)] px-3 py-2 text-[12px] font-semibold text-[var(--ui-on-ink)] disabled:opacity-50"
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

  const toggleHidden = async () => {
    setActionError(null);
    try {
      await setInstagramCommentHidden(igId, c.comment_id!, !c.hidden);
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
      await deleteInstagramComment(igId, c.comment_id!);
      onChanged();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : m.deleteError);
      setConfirmDel(false);
    }
  };

  return (
    <li className={child ? "border-s-2 border-[var(--ui-line)] py-2 ps-4" : "border-b border-[var(--ui-line)] py-3 last:border-0"}>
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
            {c.hidden && <Chip>{m.hidden}</Chip>}
            {c.deleted_at && <Chip>{m.deleted}</Chip>}
            {c.status === "failed" && <Chip>{m.failed}</Chip>}
            {!inbound && c.status === "sent" && <Chip>{m.youChip}</Chip>}
          </p>
          {c.status === "failed" && c.error && (
            <p className="mt-1 text-[12px] text-red-600 dark:text-red-400">
              {m.refused}
            </p>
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
                className={`${INK} underline-offset-2 hover:underline`}
              >
                {replying ? m.cancel : m.reply}
              </button>
              <button
                type="button"
                onClick={() => void toggleHidden()}
                className={`${INK2} underline-offset-2 hover:underline`}
              >
                {c.hidden ? m.unhide : m.hide}
              </button>
              <button
                type="button"
                onClick={() => void remove()}
                className="text-red-600 underline-offset-2 hover:underline dark:text-red-400"
              >
                {confirmDel ? m.reallyDelete : m.delete}
              </button>
            </div>
          )}
          {replying && c.comment_id && (
            <ReplyBox igId={igId} commentId={c.comment_id} onSent={onChanged} />
          )}
        </div>
        <MediaThumb mediaId={c.media_id} thumbs={thumbs} />
      </div>
    </li>
  );
}

export default function CommentsTab({
  igId,
  accountUsername,
}: {
  igId: string;
  accountUsername?: string | null;
}) {
  const [comments, setComments] = useState<InstagramStoredComment[] | null>(null);
  const [thumbs, setThumbs] = useState<Record<string, string | null>>({});
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [reload, setReload] = useState(0);
  const { t, locale } = useI18n();
  const m = t.channelHub.instagram.comments;
  const fmt = (n: number) =>
    new Intl.NumberFormat(locale === "ar" ? "ar-SA" : "en-US").format(n);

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
      fetchInstagramComments(igId),
      fetchInstagramPosts(igId).catch(() => null),
    ]).then(
      ([inbox, posts]) => {
        if (cancelled) return;
        setComments(inbox.comments);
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
          className="ui-btn mt-3 rounded-lg bg-[var(--ui-surface)] px-4 py-2.5 text-[12px] font-semibold text-[var(--ui-ink)]"
        >
          {m.retry}
        </button>
      </div>
    );
  }

  const rows = comments ?? [];
  if (rows.length === 0) {
    return (
      <div>
        <AutopilotCard igId={igId} />
        <p className={`text-[13px] ${INK2}`}>{m.empty}</p>
      </div>
    );
  }

  // Newest conversation first; a thread reads oldest → newest, replies
  // indented under the comment they answer.
  const tops = rows
    .filter((c) => !c.parent_comment_id)
    .sort((a, b) => (a.created_at < b.created_at ? 1 : -1));
  const byParent = new Map<string, InstagramStoredComment[]>();
  for (const c of rows) {
    if (!c.parent_comment_id) continue;
    const list = byParent.get(c.parent_comment_id) ?? [];
    list.push(c);
    byParent.set(c.parent_comment_id, list);
  }

  return (
    <section>
      <AutopilotCard igId={igId} />
      <div className="flex flex-wrap items-baseline justify-between gap-2 pb-3">
        <h3 className={`text-[15px] font-semibold ${INK}`}>{m.title}</h3>
        <span className={`text-[12px] ${INK2}`}>
          {fill(m.stored, { count: fmt(rows.length) })}
        </span>
      </div>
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
    </section>
  );
}
