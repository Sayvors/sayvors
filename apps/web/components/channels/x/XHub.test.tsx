import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { xStatusQueryKey } from "@/lib/x-status";
import XHub from "./XHub";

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

function renderHub(accounts: object[] = []) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  client.setQueryData(xStatusQueryKey, { enabled: true, accounts });
  return render(
    <QueryClientProvider client={client}>
      <XHub />
    </QueryClientProvider>,
  );
}

afterEach(cleanup);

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
