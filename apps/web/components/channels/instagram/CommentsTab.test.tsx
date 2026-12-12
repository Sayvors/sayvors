import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import en from "@/lib/i18n/en";
import * as api from "@/lib/api-meta";
import CommentsTab from "./CommentsTab";

vi.mock("@/lib/api-meta", () => ({
  fetchInstagramComments: vi.fn(),
  fetchInstagramPosts: vi.fn(),
  replyToInstagramComment: vi.fn(),
  setInstagramCommentHidden: vi.fn(),
  deleteInstagramComment: vi.fn(),
}));
vi.mock("@/lib/use-inbox-realtime", () => ({ useInboxRealtime: () => {} }));
vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ t: en, locale: "en" }),
}));
vi.mock("next/image", () => ({
  default: (props: Record<string, unknown>) => {
    // eslint-disable-next-line @next/next/no-img-element
    return <img alt="" {...(props as { src?: string })} />;
  },
}));

const mocked = vi.mocked(api);

const base = {
  media_id: null,
  author_name: "other",
  hidden: false,
  status: "received",
  error: null,
  deleted_at: null,
  platform_timestamp: "2026-12-12T10:00:00Z",
  created_at: "2026-12-12T10:00:00Z",
};

const COMMENTS = [
  { ...base, id: "1", comment_id: "c1", parent_comment_id: null, direction: "inbound", content: "Do you open on Friday?" },
  { ...base, id: "2", comment_id: "c2", parent_comment_id: null, direction: "inbound", content: "Loved the coffee" },
  { ...base, id: "3", comment_id: "c2-reply", parent_comment_id: "c2", direction: "outbound", content: "Thank you!", hidden: false },
  { ...base, id: "4", comment_id: "c3", parent_comment_id: null, direction: "inbound", content: "spammy", hidden: true },
];

beforeEach(() => {
  mocked.fetchInstagramComments.mockResolvedValue({ comments: COMMENTS } as never);
  mocked.fetchInstagramPosts.mockResolvedValue({ posts: [] } as never);
  mocked.setInstagramCommentHidden.mockResolvedValue(undefined as never);
  mocked.deleteInstagramComment.mockResolvedValue(undefined as never);
  mocked.replyToInstagramComment.mockResolvedValue(undefined as never);
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function rowFor(text: string): HTMLElement {
  const li = screen.getByText(text).closest("li");
  if (!li) throw new Error(`row for ${text} not found`);
  return li as HTMLElement;
}

describe("Instagram comments queue", () => {
  it("counts what needs a reply and what is hidden", async () => {
    render(<CommentsTab igId="178" />);

    expect(await screen.findByText(/Needs reply/)).toBeInTheDocument();
    // c1 is unanswered; c2 has an outbound answer; c3 is hidden.
    const needs = screen.getByRole("button", { name: /Needs reply/ });
    expect(needs).toHaveTextContent("1");
    expect(screen.getByRole("button", { name: /Hidden/ })).toHaveTextContent("1");
  });

  it("the needs-reply filter hides answered and hidden comments", async () => {
    render(<CommentsTab igId="178" />);
    await screen.findByText("Do you open on Friday?");

    fireEvent.click(screen.getByRole("button", { name: /Needs reply/ }));

    expect(screen.getByText("Do you open on Friday?")).toBeInTheDocument();
    expect(screen.queryByText("Loved the coffee")).not.toBeInTheDocument();
    expect(screen.queryByText("spammy")).not.toBeInTheDocument();
  });

  it("hide is optimistic and calls the API", async () => {
    render(<CommentsTab igId="178" />);
    await screen.findByText("Do you open on Friday?");
    const row = rowFor("Do you open on Friday?");

    fireEvent.click(within(row).getByRole("button", { name: "Hide" }));

    // Flips immediately, before the refetch.
    expect(await within(row).findByRole("button", { name: "Unhide" })).toBeInTheDocument();
    await waitFor(() =>
      expect(mocked.setInstagramCommentHidden).toHaveBeenCalledWith("178", "c1", true),
    );
  });

  it("delete asks first and can be cancelled", async () => {
    render(<CommentsTab igId="178" />);
    await screen.findByText("Do you open on Friday?");
    const row = rowFor("Do you open on Friday?");

    fireEvent.click(within(row).getByRole("button", { name: "Delete" }));
    expect(mocked.deleteInstagramComment).not.toHaveBeenCalled();
    expect(within(row).getByRole("button", { name: "Really delete?" })).toBeInTheDocument();

    fireEvent.click(within(row).getByRole("button", { name: "Cancel" }));
    expect(within(row).queryByRole("button", { name: "Really delete?" })).not.toBeInTheDocument();

    fireEvent.click(within(row).getByRole("button", { name: "Delete" }));
    fireEvent.click(within(row).getByRole("button", { name: "Really delete?" }));
    await waitFor(() =>
      expect(mocked.deleteInstagramComment).toHaveBeenCalledWith("178", "c1"),
    );
  });

  it("a reply is sent with the draft text", async () => {
    render(<CommentsTab igId="178" />);
    await screen.findByText("Do you open on Friday?");
    const row = rowFor("Do you open on Friday?");

    fireEvent.click(within(row).getByRole("button", { name: "Reply" }));
    const box = within(row).getByRole("textbox", { name: /Write a reply/ });
    fireEvent.change(box, { target: { value: "We do, until 10pm!" } });
    fireEvent.click(within(row).getByRole("button", { name: "Send reply" }));

    await waitFor(() =>
      expect(mocked.replyToInstagramComment).toHaveBeenCalledWith(
        "178", "c1", "We do, until 10pm!",
      ),
    );
  });
});
