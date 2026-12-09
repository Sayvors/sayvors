import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/lib/api-rag";
import { xStatusQueryKey } from "@/lib/x-status";
import XHub from "./XHub";

vi.mock("@/lib/api-rag", () => ({ apiFetch: vi.fn() }));

const mockedFetch = vi.mocked(apiFetch);

vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: React.ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}));

vi.mock("./MentionsTab", () => ({
  default: ({ channelId }: { channelId: string }) => (
    <div>MENTIONS-FOR-{channelId}</div>
  ),
}));

const ACCOUNT = {
  id: "c1",
  display_name: "Sayvors",
  avatar_url: null,
  status: "active",
  platform_user_id: "1",
  username: "sayvors",
  description: "We build software.",
  followers: 12,
};

function renderHub(accounts: object[] = [], usage?: object) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  client.setQueryData(xStatusQueryKey, { enabled: true, accounts, usage });
  return render(
    <QueryClientProvider client={client}>
      <XHub />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  mockedFetch.mockResolvedValue({});
});

afterEach(() => {
  cleanup();
  mockedFetch.mockReset();
});

describe("X hub", () => {
  it("offers connect when no account is linked", () => {
    renderHub();

    expect(screen.getByRole("link", { name: "Connect X" })).toHaveAttribute(
      "href",
      "/dashboard/channels/x/connect",
    );
  });

  it("is management only: no DM or Post surface of its own", () => {
    renderHub([ACCOUNT]);

    expect(screen.getAllByText(/@sayvors/).length).toBeGreaterThan(0);
    // DMs and Posts live in the shared inbox / publish screens.
    expect(screen.getByRole("link", { name: "Inbox (DMs)" })).toHaveAttribute(
      "href",
      "/dashboard/channels/inbox",
    );
    expect(screen.getByRole("link", { name: "Publish a Post" })).toHaveAttribute(
      "href",
      "/dashboard/channels/publish",
    );
    expect(screen.queryByRole("button", { name: "DMs" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Posts" })).not.toBeInTheDocument();
  });

  it("mentions tab is the real management queue", () => {
    renderHub([ACCOUNT]);

    fireEvent.click(screen.getByRole("button", { name: "Mentions" }));

    expect(screen.getByText("MENTIONS-FOR-c1")).toBeInTheDocument();
  });

  it("usage card shows monthly use against the plan limit", () => {
    renderHub([ACCOUNT], {
      tenant_id: "t1",
      month: "2026-12-01",
      plan_slug: "free-trial",
      plan_name: "Free Trial",
      total_cost_usd: 0.75,
      actions: [
        {
          key: "dm_create", label: "DM messages sent", unit_cost_usd: 0.015,
          limited: true, used: 40, limit: 50, remaining: 10, cost_usd: 0.6,
          plan_limit: 50, default_limit: 50, has_override: false,
          override_limit: null, bonus: 0,
        },
        {
          key: "post_create", label: "Posts published", unit_cost_usd: 0.015,
          limited: true, used: 50, limit: 50, remaining: 0, cost_usd: 0.15,
          plan_limit: 50, default_limit: 50, has_override: false,
          override_limit: null, bonus: 0,
        },
      ],
    });

    expect(screen.getByText("X usage this month")).toBeInTheDocument();
    expect(screen.getByText(/40 \/ 50/)).toBeInTheDocument();
    expect(screen.getByText(/10 left this month/)).toBeInTheDocument();
    expect(screen.getByText(/Limit reached/)).toBeInTheDocument();
  });

  it("trend, expired banner and disconnect are wired up", async () => {
    renderHub([{
      ...ACCOUNT,
      created_at: "2026-11-01T00:00:00Z",
      follower_history: [
        { date: "2026-12-01", followers: 10 },
        { date: "2026-12-08", followers: 13 },
      ],
    }]);

    expect(screen.getByText("+3")).toBeInTheDocument();
    expect(screen.getByRole("img", { name: /Follower trend/ })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Settings" }));
    expect(await screen.findByText(/Connected since/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Disconnect X" }));
    fireEvent.click(screen.getByRole("button", { name: "Confirm disconnect" }));

    await waitFor(() =>
      expect(mockedFetch).toHaveBeenCalledWith(
        "/api/v1/channels/c1",
        expect.objectContaining({ method: "DELETE" }),
      ),
    );
  });

  it("expired connections get a reconnect banner", () => {
    renderHub([{ ...ACCOUNT, status: "expired" }]);

    expect(screen.getByText(/needs attention/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Reconnect X" })).toHaveAttribute(
      "href",
      "/dashboard/channels/x/connect",
    );
  });

  it("post analytics card shows totals and recent posts with metrics", async () => {
    mockedFetch.mockImplementation(async (url: unknown) =>
      typeof url === "string" && url.includes("/channels/x/posts")
        ? {
            posts: [{
              post_id: "9001", text: "Hello world", published_at: "2026-12-08T10:00:00Z",
              metrics: { impression_count: 1200, like_count: 30, retweet_count: 5, reply_count: 4 },
              url: "https://x.com/i/status/9001",
            }],
            totals: { posts: 3, impressions: 1200, likes: 30, replies: 4, reposts: 5, bookmarks: 2 },
          }
        : {},
    );

    renderHub([ACCOUNT]);

    expect(await screen.findByText("Posts performance")).toBeInTheDocument();
    expect(await screen.findByText("Hello world")).toBeInTheDocument();
    expect(screen.getByText("1.2K")).toBeInTheDocument();
    expect(screen.getByText(/1.2K impressions/)).toBeInTheDocument();
  });

  it("multiple connected accounts can be switched in the header", async () => {
    renderHub([ACCOUNT, { ...ACCOUNT, id: "c2", username: "otherbiz", display_name: "Other Biz" }]);

    const switcher = screen.getByLabelText("Connected X account");
    expect(switcher).toBeInTheDocument();

    fireEvent.change(switcher, { target: { value: "c2" } });

    expect(await screen.findAllByText(/@otherbiz/)).toBeTruthy();
    expect((screen.getByLabelText("Connected X account") as HTMLSelectElement).value).toBe("c2");
  });

  it("profile is read-only and points at x.com", () => {
    renderHub([ACCOUNT]);

    expect(
      screen.getByText(/Editing your X profile isn't available/),
    ).toBeInTheDocument();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open on X" })).toHaveAttribute(
      "href",
      "https://x.com/sayvors",
    );
  });
});
