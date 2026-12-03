import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

const query = vi.hoisted(() => ({
  refetch: vi.fn(),
  fetchNextPage: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
}));

const mutations = vi.hoisted(() => ({
  markOne: vi.fn(),
  markAll: vi.fn(),
  updatePref: vi.fn(),
}));

vi.mock("@tanstack/react-query", () => ({
  useQuery: vi.fn(),
  useInfiniteQuery: vi.fn(),
}));

vi.mock("@/lib/mutation-hooks", () => ({
  useMarkNotificationRead: () => ({ mutateAsync: mutations.markOne }),
  useMarkAllNotificationsRead: () => ({ mutateAsync: mutations.markAll }),
  useUpdateNotificationPref: () => ({
    mutateAsync: mutations.updatePref,
    isPending: false,
  }),
}));

vi.mock("@/lib/i18n/I18nProvider", async () => {
  const actual = await vi.importActual<typeof import("@/lib/i18n/I18nProvider")>(
    "@/lib/i18n/I18nProvider",
  );
  const en = await vi.importActual<typeof import("@/lib/i18n/en")>("@/lib/i18n/en");
  return { ...actual, useI18n: () => ({ locale: "en", dir: "ltr", t: en.default }) };
});

import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import NotificationsPage from "./page";

const item = (id: string, read = false) => ({
  id,
  type: "sync_completed",
  title: `Notification ${id}`,
  body: null,
  data: {},
  href: null,
  read_at: read ? "2026-12-03T00:00:00Z" : null,
  created_at: "2026-12-03T10:00:00Z",
});

function mockQueries({
  items = [item("n1"), item("n2", true)],
  error = false,
}: { items?: ReturnType<typeof item>[]; error?: boolean } = {}) {
  vi.mocked(useQuery).mockImplementation((options: { queryKey: readonly unknown[] }) => {
    const key = options.queryKey.join(":");
    if (key === "notifications:settings") {
      return { data: { messages: true, leads: false, tickets: true }, isPending: false } as never;
    }
    if (key === "notifications:categories") {
      return {
        data: { categories: { all: { total: items.length, unread: 1 } } },
        isPending: false,
      } as never;
    }
    throw new Error(`unexpected query ${key}`);
  });
  vi.mocked(useInfiniteQuery).mockReturnValue({
    data: { pages: [{ items, total: items.length, unread: 1 }] },
    isPending: false,
    isError: error,
    isFetchingNextPage: false,
    hasNextPage: false,
    refetch: query.refetch,
    fetchNextPage: query.fetchNextPage,
  } as never);
}

beforeEach(() => {
  vi.clearAllMocks();
  mutations.markOne.mockResolvedValue(undefined);
  mutations.markAll.mockResolvedValue(undefined);
  mutations.updatePref.mockResolvedValue(undefined);
  query.refetch.mockResolvedValue(undefined);
  query.fetchNextPage.mockResolvedValue(undefined);
  mockQueries();
});

describe("NotificationsPage on TanStack Query", () => {
  it("renders the cached list and unread summary on mount", () => {
    render(<NotificationsPage />);
    expect(screen.getByText("Notification n1")).toBeInTheDocument();
    expect(screen.getByText("Notification n2")).toBeInTheDocument();
    expect(screen.getByText(/1 unread/)).toBeInTheDocument();
  });

  it("marks a notification read through the mutation hook", async () => {
    render(<NotificationsPage />);
    fireEvent.click(screen.getByText("Notification n1"));
    await waitFor(() => expect(mutations.markOne).toHaveBeenCalledWith("n1"));
  });

  it("marks all read through the mutation hook", async () => {
    render(<NotificationsPage />);
    fireEvent.click(screen.getByRole("button", { name: "Mark all read" }));
    await waitFor(() => expect(mutations.markAll).toHaveBeenCalled());
  });

  it("updates a live-toast pref through the mutation hook", async () => {
    render(<NotificationsPage />);
    fireEvent.click(screen.getAllByRole("switch")[0]);
    await waitFor(() =>
      expect(mutations.updatePref).toHaveBeenCalledWith({ key: "messages", value: false }),
    );
  });

  it("shows a retry state when the list query fails", () => {
    mockQueries({ error: true });
    render(<NotificationsPage />);
    expect(screen.getByText("Could not load notifications.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(query.refetch).toHaveBeenCalled();
  });
});
