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

vi.mock("@/app/dashboard/inbox/InboxView", () => ({
  default: () => <div>INBOX-FOR-X</div>,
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

  it("shows the account header and the X inbox", () => {
    renderHub([ACCOUNT]);

    expect(screen.getByText(/@sayvors/)).toBeInTheDocument();
    expect(screen.getByText("INBOX-FOR-X")).toBeInTheDocument();
  });

  it("profile tab is read-only and points at x.com", () => {
    renderHub([ACCOUNT]);

    fireEvent.click(screen.getByRole("button", { name: "Profile" }));

    expect(screen.getByText(/Editing your X profile isn't available/)).toBeInTheDocument();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open on X" })).toHaveAttribute(
      "href",
      "https://x.com/sayvors",
    );
  });
});
