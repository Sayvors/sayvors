"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { apiFetch } from "@/lib/api-rag";

interface Mention {
  id: string;
  post_id: string;
  author_username: string | null;
  author_name: string | null;
  text: string;
  kind: string;
  status: string;
  draft_text: string | null;
  reply_post_id: string | null;
  last_error: string | null;
  decision: string | null;
  decision_reason: string | null;
  action_status: string | null;
  created_at: string;
  url: string;
}

interface MentionList {
  items: Mention[];
  total: number;
}

export const mentionsQueryKey = (channelId: string) =>
  ["x", "mentions", channelId] as const;

const PAGE = 50;
const MAX_CHARS = 280;

const FILTERS = [
  { key: "all", label: "All" },
  { key: "new", label: "New" },
  { key: "drafted", label: "Drafted" },
  { key: "sent", label: "Sent" },
  { key: "discarded", label: "Discarded" },
] as const;
type MentionFilter = (typeof FILTERS)[number]["key"];

export default function MentionsTab({ channelId }: { channelId: string }) {
  const queryClient = useQueryClient();
  const [limit, setLimit] = useState(PAGE);
  const [filter, setFilter] = useState<MentionFilter>("all");
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [confirming, setConfirming] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const query = useQuery({
    queryKey: [...mentionsQueryKey(channelId), limit, filter],
    queryFn: () =>
      apiFetch(
        `/api/v1/channels/x/mentions?channel_id=${encodeURIComponent(channelId)}&limit=${limit}` +
          (filter === "all" ? "" : `&status=${filter}`),
      ) as Promise<MentionList>,
  });

  const act = useMutation({
    mutationFn: ({
      id,
      action,
      text,
    }: {
      id: string;
      action: "draft" | "send" | "discard";
      text?: string;
    }) =>
      apiFetch(`/api/v1/channels/x/mentions/${id}/${action}`, {
        method: "POST",
        ...(text !== undefined ? { body: JSON.stringify({ text }) } : {}),
      }),
    onSuccess: () => {
      setError(null);
      setConfirming(null);
      void queryClient.invalidateQueries({ queryKey: mentionsQueryKey(channelId) });
    },
    onError: (e) =>
      setError(e instanceof Error ? e.message : "That action failed"),
  });

  if (query.isPending) {
    return <p className="p-6 text-[13px] text-ink/65">Loading mentions…</p>;
  }
  if (query.isError) {
    return (
      <p role="alert" className="p-6 text-[13px] font-semibold text-red-600">
        {query.error instanceof Error ? query.error.message : "Could not load mentions"}
      </p>
    );
  }

  const filterChips = (
    <div className="flex flex-wrap gap-1.5" role="group" aria-label="Filter mentions by status">
      {FILTERS.map((f) => (
        <button
          key={f.key}
          onClick={() => {
            setFilter(f.key);
            setLimit(PAGE);
          }}
          aria-pressed={filter === f.key}
          className={`rounded-full px-3 py-1 text-[11px] font-semibold transition ${
            filter === f.key
              ? "bg-deep-violet text-white"
              : "border border-ink/10 text-ink/65 hover:bg-ink/[0.03] dark:border-fog/10 dark:text-fog/65"
          }`}
        >
          {f.label}
        </button>
      ))}
    </div>
  );

  const items = query.data?.items ?? [];
  if (items.length === 0) {
    return (
      <div className="w-full max-w-md space-y-3 px-4 py-4 sm:px-6 sm:py-6">
        {filterChips}
        <div className="rounded-[8px] border border-ink/[0.06] bg-white p-6 text-center dark:border-fog/[0.06] dark:bg-ink">
          <p className="text-[14px] font-bold text-ink dark:text-fog">
            {filter === "all" ? "No mentions yet" : "No mentions with this status"}
          </p>
          <p className="mt-2 text-[12px] leading-relaxed text-ink/65 dark:text-fog/65">
            {filter === "all"
              ? "New @mentions, replies and quotes of this account appear here to answer."
              : "Try another filter above."}
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="h-full overflow-y-auto p-4 sm:p-6">
      <div className="w-full space-y-3">
        {filterChips}
        {error && (
          <p role="alert" className="rounded-[8px] border border-red-200 bg-red-50 p-3 text-[12px] font-semibold text-red-700">
            {error}
          </p>
        )}

        {items.map((mention) => {
          const draft = drafts[mention.id] ?? mention.draft_text ?? "";
          const busy = act.isPending && act.variables?.id === mention.id;
          const answered = mention.status === "sent";
          const closed = answered || mention.status === "discarded" || mention.status === "sending";
          return (
            <article
              key={mention.id}
              className="rounded-[8px] border border-ink/[0.06] bg-white p-4 dark:border-fog/[0.06] dark:bg-ink"
            >
              <header className="flex flex-wrap items-center gap-2">
                <span className="text-[13px] font-bold text-ink dark:text-fog">
                  {mention.author_name || (mention.author_username ? `@${mention.author_username}` : "Someone")}
                </span>
                {mention.author_username && (
                  <span className="text-[11px] text-ink/65 dark:text-fog/65">
                    @{mention.author_username}
                  </span>
                )}
                <span className="rounded-full bg-deep-violet/[0.07] px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-deep-violet">
                  {mention.kind}
                </span>
                <span className="ml-auto text-[11px] text-ink/65 dark:text-fog/65">
                  {new Date(mention.created_at).toLocaleString()}
                </span>
              </header>

              <p className="mt-2 whitespace-pre-wrap text-[13px] leading-relaxed text-ink/70 dark:text-fog/70">
                {mention.text}
              </p>

              <div className="mt-2 flex flex-wrap items-center gap-3 text-[11px]">
                <a
                  href={mention.url}
                  target="_blank"
                  rel="noreferrer"
                  className="font-semibold text-deep-violet underline underline-offset-2"
                >
                  View on X
                </a>
                <span className="font-semibold uppercase tracking-wide text-ink/65 dark:text-fog/65">
                  {mention.status}
                </span>
                {mention.action_status && (
                  <span
                    title={mention.decision_reason ?? undefined}
                    className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide ${
                      mention.action_status === "done"
                        ? "bg-emerald-500/10 text-emerald-600"
                        : mention.action_status === "failed"
                          ? "bg-red-500/10 text-red-600"
                          : "bg-ink/[0.05] text-ink/65 dark:bg-fog/[0.06] dark:text-fog/65"
                    }`}
                  >
                    AI {mention.decision ?? mention.action_status}
                    {mention.action_status === "dry_run" ? " (dry run)" : ""}
                  </span>
                )}
                {mention.reply_post_id && (
                  <a
                    href={`https://x.com/i/status/${mention.reply_post_id}`}
                    target="_blank"
                    rel="noreferrer"
                    className="font-semibold text-emerald-600 underline underline-offset-2"
                  >
                    Your reply
                  </a>
                )}
              </div>

              {mention.last_error && (
                <p className="mt-2 rounded-[8px] bg-amber-50 p-2 text-[11px] font-semibold text-amber-700">
                  {mention.last_error}
                </p>
              )}

              {!closed && (
                <div className="mt-3 border-t border-ink/[0.06] pt-3 dark:border-fog/[0.08]">
                  <textarea
                    value={draft}
                    onChange={(e) => {
                      if (e.target.value.length > MAX_CHARS) return;
                      setDrafts((prev) => ({ ...prev, [mention.id]: e.target.value }));
                    }}
                    rows={3}
                    placeholder="Write a public reply…"
                    className="w-full rounded-[8px] border border-ink/10 bg-white p-2.5 text-[13px] text-ink outline-none focus:border-deep-violet dark:border-fog/10 dark:bg-ink dark:text-fog"
                  />
                  <div className="mt-2 flex flex-wrap items-center gap-2">
                    <span className="text-[11px] text-ink/65 dark:text-fog/65">
                      {draft.length}/{MAX_CHARS}
                    </span>
                    <button
                      onClick={() =>
                        act.mutate({ id: mention.id, action: "draft", text: draft })
                      }
                      disabled={busy || !draft.trim()}
                      className="rounded-[8px] border border-ink/10 px-3 py-1.5 text-[11px] font-semibold text-ink/60 transition hover:bg-ink/[0.03] disabled:opacity-40 dark:border-fog/10 dark:text-fog/60"
                    >
                      Save draft
                    </button>
                    {confirming === mention.id ? (
                      <>
                        <button
                          onClick={() =>
                            act.mutate({ id: mention.id, action: "send", text: draft })
                          }
                          disabled={busy}
                          className="rounded-[8px] bg-red-600 px-3 py-1.5 text-[11px] font-bold text-white disabled:opacity-40"
                        >
                          {busy ? "Sending…" : "Confirm public reply"}
                        </button>
                        <button
                          onClick={() => setConfirming(null)}
                          className="text-[11px] font-semibold text-ink/65 underline underline-offset-2"
                        >
                          Cancel
                        </button>
                      </>
                    ) : (
                      <button
                        onClick={() => setConfirming(mention.id)}
                        disabled={!draft.trim()}
                        className="rounded-[8px] bg-deep-violet px-3 py-1.5 text-[11px] font-bold text-white disabled:opacity-40"
                      >
                        Send reply
                      </button>
                    )}
                    <button
                      onClick={() => act.mutate({ id: mention.id, action: "discard" })}
                      disabled={busy}
                      className="ml-auto text-[11px] font-semibold text-ink/65 underline underline-offset-2 disabled:opacity-40 dark:text-fog/65"
                    >
                      Discard
                    </button>
                  </div>
                  <p className="mt-2 text-[10px] leading-relaxed text-ink/65 dark:text-fog/65">
                    Replies are public and are never sent automatically.
                  </p>
                </div>
              )}
            </article>
          );
        })}

        {(query.data?.total ?? 0) > items.length && (
          <button
            onClick={() => setLimit((n) => n + PAGE)}
            className="w-full rounded-[8px] border border-ink/10 py-2 text-[12px] font-semibold text-ink/65 hover:bg-ink/[0.02] dark:border-fog/10 dark:text-fog/65"
          >
            Show more
          </button>
        )}
      </div>
    </div>
  );
}
