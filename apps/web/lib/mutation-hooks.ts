"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  approveReply,
  editReply,
  refreshIssues,
  updateIssue,
  updateProblemIssue,
  type LocationIssue,
  type ProblemIssue,
  type ReviewReplyDTO,
} from "@/lib/api-analytics";
import { updateReviewIssue, type ReviewIssue, type ReviewIssuePatch } from "@/lib/api-review-issues";
import { apiFetch } from "@/lib/api-rag";
import { queryKeys } from "@/lib/query-keys";

/**
 * Reusable mutation hooks with cache invalidation.
 *
 * Each hook wraps one admin/owner action and invalidates the TanStack Query
 * keys it affects, so callers never have to remember to refetch. Mutations
 * surface errors via the returned `error`/`isError` (and an optional
 * `onError` callback) — they never throw into the render path.
 *
 * Adoption is incremental: pages can keep their existing hand-rolled flows
 * and swap in these hooks one call site at a time.
 */

/** Approve a drafted reply and publish it to Google. */
export function useApproveReply() {
  const queryClient = useQueryClient();
  return useMutation<ReviewReplyDTO, Error, { channelId: string; replyId: string }>({
    mutationFn: ({ channelId, replyId }) => approveReply(channelId, replyId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["channels"] });
      void queryClient.invalidateQueries({ queryKey: ["review-issues"] });
    },
  });
}

/** Edit a drafted reply's text. */
export function useEditReply() {
  const queryClient = useQueryClient();
  return useMutation<
    ReviewReplyDTO,
    Error,
    { channelId: string; replyId: string; replyText: string }
  >({
    mutationFn: ({ channelId, replyId, replyText }) => editReply(channelId, replyId, replyText),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["channels"] });
    },
  });
}

/** Patch a review ticket (status, priority, notes, ...). */
export function useUpdateReviewIssue() {
  const queryClient = useQueryClient();
  return useMutation<ReviewIssue, Error, { id: string; patch: ReviewIssuePatch }>({
    mutationFn: ({ id, patch }) => updateReviewIssue(id, patch),
    onSuccess: (row) => {
      queryClient.setQueryData(
        ["review-issues", "list", "", true, 200],
        (old: { issues: ReviewIssue[]; total: number } | undefined) =>
          old ? { ...old, issues: old.issues.map((x) => (x.id === row.id ? row : x)) } : old,
      );
      void queryClient.invalidateQueries({ queryKey: ["review-issues"] });
    },
  });
}

/** Save a channel's auto-reply / response-engine config. */
export function useUpdateChannelConfig() {
  const queryClient = useQueryClient();
  return useMutation<
    unknown,
    Error,
    { channelId: string; body: Record<string, unknown> }
  >({
    mutationFn: async ({ channelId, body }) => {
      return apiFetch(`/api/v1/channels/${channelId}/autoreply`, {
        method: "PUT",
        body: JSON.stringify(body),
      });
    },
    onSuccess: (_data, { channelId }) => {
      void queryClient.invalidateQueries({ queryKey: ["channels"] });
      void queryClient.invalidateQueries({ queryKey: ["channels", "autoreply", channelId] });
    },
  });
}

/** Delete a channel connection. */
export function useDeleteChannel() {
  const queryClient = useQueryClient();
  return useMutation<void, Error, { channelId: string }>({
    mutationFn: async ({ channelId }) => {
      await apiFetch(`/api/v1/channels/${channelId}`, { method: "DELETE" });
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["channels"] });
    },
  });
}

/* ── Notifications ─────────────────────────────────────────────────────── */

type NotificationRow = { id: string; read_at: string | null };
type NotificationPage = {
  pages: { items?: NotificationRow[]; total?: number; unread?: number }[];
};

function patchNotificationPages(
  client: ReturnType<typeof useQueryClient>,
  change: (row: NotificationRow) => NotificationRow,
): void {
  client.setQueriesData<NotificationPage>(
    { queryKey: ["notifications", "list"] },
    (old) =>
      old?.pages
        ? {
            ...old,
            pages: old.pages.map((page) => ({
              ...page,
              items: (page.items ?? []).map(change),
            })),
          }
        : old,
  );
}

function invalidateNotificationReads(client: ReturnType<typeof useQueryClient>): void {
  void client.invalidateQueries({ queryKey: ["notifications", "list"] });
  void client.invalidateQueries({ queryKey: queryKeys.notifications.categories() });
}

/** Toggle a live-toast preference with optimistic, rolled-back state. */
export function useUpdateNotificationPref() {
  const client = useQueryClient();
  const key = queryKeys.notifications.settings();
  return useMutation<
    unknown,
    Error,
    { key: "messages" | "leads" | "tickets"; value: boolean },
    { previous?: Record<string, unknown> }
  >({
    mutationFn: ({ key: pref, value }) =>
      apiFetch("/api/v1/notifications/settings", {
        method: "PATCH",
        body: JSON.stringify({ [pref]: value }),
      }),
    onMutate: async ({ key: pref, value }) => {
      await client.cancelQueries({ queryKey: key });
      const previous = client.getQueryData<Record<string, unknown>>(key);
      client.setQueryData(key, { ...(previous ?? {}), [pref]: value });
      return { previous };
    },
    onError: (_error, _vars, context) => {
      if (context?.previous) client.setQueryData(key, context.previous);
    },
    onSettled: () => {
      void client.invalidateQueries({ queryKey: key });
    },
  });
}

/** Mark one notification read; list cache is patched before the network call. */
export function useMarkNotificationRead() {
  const client = useQueryClient();
  return useMutation<unknown, Error, string>({
    mutationFn: (id) =>
      apiFetch(`/api/v1/notifications/${id}/read`, { method: "POST" }),
    onMutate: async (id) => {
      await client.cancelQueries({ queryKey: ["notifications", "list"] });
      patchNotificationPages(client, (row) =>
        row.id === id ? { ...row, read_at: new Date().toISOString() } : row,
      );
    },
    onSettled: () => invalidateNotificationReads(client),
  });
}

/** Mark every notification read. */
export function useMarkAllNotificationsRead() {
  const client = useQueryClient();
  return useMutation<unknown, Error, void>({
    mutationFn: () =>
      apiFetch("/api/v1/notifications/read-all", { method: "POST" }),
    onMutate: async () => {
      await client.cancelQueries({ queryKey: ["notifications", "list"] });
      const now = new Date().toISOString();
      patchNotificationPages(client, (row) => ({ ...row, read_at: row.read_at ?? now }));
    },
    onSettled: () => invalidateNotificationReads(client),
  });
}

/** Any outbox reply action; invalidates the outbox and channel caches. */
export function useOutboxReplyAction() {
  const client = useQueryClient();
  return useMutation<unknown, Error, () => Promise<unknown>>({
    mutationFn: (action) => action(),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.outbox.all() });
      void client.invalidateQueries({ queryKey: queryKeys.channels.all() });
    },
  });
}

/* ── Review issues ─────────────────────────────────────────────────────── */

type IssuesPageData = {
  items: LocationIssue[];
  problem_items?: ProblemIssue[];
  held_out?: { total: number; reviewable: number; reviews: number };
};

function patchIssueCache(
  client: ReturnType<typeof useQueryClient>,
  id: string,
  change: (row: LocationIssue) => LocationIssue,
): void {
  client.setQueriesData<IssuesPageData>(
    { queryKey: queryKeys.issues.list("") },
    (old) =>
      old?.items
        ? {
            ...old,
            items: old.items.map((row) => (row.id === id ? change(row) : row)),
          }
        : old,
  );
}

function patchProblemCache(
  client: ReturnType<typeof useQueryClient>,
  id: string,
  change: (row: ProblemIssue) => ProblemIssue,
): void {
  client.setQueriesData<IssuesPageData>(
    { queryKey: queryKeys.issues.list("") },
    (old) =>
      old?.problem_items
        ? {
            ...old,
            problem_items: old.problem_items.map((row) =>
              row.id === id ? change(row) : row,
            ),
          }
        : old,
  );
}

/** Re-read Google reviews for the selected scope, then refresh the lists. */
export function useRefreshIssues() {
  const client = useQueryClient();
  return useMutation<
    { created: number; updated: number },
    Error,
    string | null
  >({
    mutationFn: (channelId) => refreshIssues(channelId),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: queryKeys.issues.all() });
      void client.invalidateQueries({ queryKey: queryKeys.channels.all() });
    },
  });
}

/** Patch one location issue; cache is updated immediately. */
export function useUpdateIssue() {
  const client = useQueryClient();
  return useMutation<
    LocationIssue,
    Error,
    { id: string; patch: Parameters<typeof updateIssue>[1] }
  >({
    mutationFn: ({ id, patch }) => updateIssue(id, patch),
    onSuccess: (row) => {
      patchIssueCache(client, row.id, () => row);
      void client.invalidateQueries({ queryKey: queryKeys.issues.all() });
    },
  });
}

/** Patch one problem issue; cache is updated immediately. */
export function useUpdateProblemIssue() {
  const client = useQueryClient();
  return useMutation<
    ProblemIssue,
    Error,
    { id: string; patch: Parameters<typeof updateProblemIssue>[1] }
  >({
    mutationFn: ({ id, patch }) => updateProblemIssue(id, patch),
    onSuccess: (row) => {
      patchProblemCache(client, row.id, () => row);
      void client.invalidateQueries({ queryKey: queryKeys.issues.all() });
    },
  });
}