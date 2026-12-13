import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/lib/api-rag";
import MentionsTab from "./MentionsTab";

vi.mock("@/lib/api-rag", () => ({ apiFetch: vi.fn() }));

const mockedFetch = vi.mocked(apiFetch);

const MENTION = {
  id: "m1",
  post_id: "9001",
  author_username: "other",
  author_name: "Other User",
  text: "hey @sayvors, is this thing on?",
  kind: "mention",
  status: "new",
  draft_text: null,
  reply_post_id: null,
  last_error: null,
  created_at: "2026-12-08T10:00:00Z",
  url: "https://x.com/other/status/9001",
};

function renderTab() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <MentionsTab channelId="x-ch" />
    </QueryClientProvider>,
  );
}

afterEach(() => {
  cleanup();
  mockedFetch.mockReset();
});

describe("X mentions tab", () => {
  it("lists mentions with a link to the original post", async () => {
    mockedFetch.mockResolvedValue({ items: [MENTION], total: 1 });

    renderTab();

    expect(await screen.findByText(MENTION.text)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "View on X" })).toHaveAttribute(
      "href",
      MENTION.url,
    );
  });

  it("requires the confirmation before a public reply is sent", async () => {
    mockedFetch.mockResolvedValue({ items: [MENTION], total: 1 });

    renderTab();

    const box = await screen.findByPlaceholderText("Write a public reply…");
    fireEvent.change(box, { target: { value: "@other it is!" } });
    fireEvent.click(screen.getByRole("button", { name: "Send reply" }));

    expect(mockedFetch).not.toHaveBeenCalledWith(
      expect.stringContaining("/send"),
      expect.anything(),
    );

    fireEvent.click(screen.getByRole("button", { name: "Confirm public reply" }));

    await waitFor(() =>
      expect(mockedFetch).toHaveBeenCalledWith(
        "/api/v1/channels/x/mentions/m1/send",
        expect.objectContaining({
          method: "POST",
          body: JSON.stringify({ text: "@other it is!" }),
        }),
      ),
    );
  });

  it("shows an honest empty state", async () => {
    mockedFetch.mockResolvedValue({ items: [], total: 0 });

    renderTab();

    expect(await screen.findByText("No mentions yet")).toBeInTheDocument();
  });

  it("status filter chips re-query with the status parameter", async () => {
    mockedFetch.mockResolvedValue({ items: [MENTION], total: 1 });

    renderTab();
    await screen.findByText(MENTION.text);

    fireEvent.click(screen.getByRole("button", { name: "Sent" }));

    await waitFor(() =>
      expect(mockedFetch).toHaveBeenCalledWith(
        expect.stringContaining("status=sent"),
      ),
    );
  });
});
