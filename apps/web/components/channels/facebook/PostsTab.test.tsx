import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import en from "@/lib/i18n/en";
import * as api from "@/lib/api-meta";
import PostsTab from "./PostsTab";

vi.mock("@/lib/api-meta", () => ({
  fetchFacebookPosts: vi.fn(),
  fetchFacebookScheduledPosts: vi.fn(),
  fetchFacebookComments: vi.fn(),
  replyToFacebookComment: vi.fn(),
  setFacebookCommentHidden: vi.fn(),
  deleteFacebookComment: vi.fn(),
}));
vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ t: en, locale: "en" }),
}));
vi.mock("./FacebookPostComposer", () => ({
  default: () => <div>COMPOSER</div>,
}));
vi.mock("next/image", () => ({
  default: (props: Record<string, unknown>) => {
    // eslint-disable-next-line @next/next/no-img-element
    return <img alt="" {...(props as { src?: string })} />;
  },
}));

const mocked = vi.mocked(api);

const POST = {
  id: "p1",
  message: "Hello Page",
  permalink_url: "https://facebook.com/p1",
  full_picture: null,
  from_name: "Anmol",
  like_count: 3,
  comments_count: 1,
  created_time: "2026-12-12T10:00:00Z",
  images: ["https://img/1.jpg"],
  videos: ["https://vid/1.mp4"],
  audios: ["https://aud/1.mp3"],
};

const COMMENT = {
  id: "c1",
  comment_id: "c1",
  parent_comment_id: null,
  media_id: null,
  direction: "inbound",
  content: "Nice post",
  author_name: "Sara",
  hidden: false,
  status: "received",
  error: null,
  deleted_at: null,
  platform_timestamp: "2026-12-12T10:00:00Z",
  created_at: "2026-12-12T10:00:00Z",
};

beforeEach(() => {
  mocked.fetchFacebookPosts.mockResolvedValue({ posts: [POST], unavailable: null } as never);
  mocked.fetchFacebookScheduledPosts.mockResolvedValue({ posts: [] } as never);
  mocked.fetchFacebookComments.mockResolvedValue({ comments: [COMMENT] } as never);
  mocked.replyToFacebookComment.mockResolvedValue(undefined as never);
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("Facebook posts", () => {
  it("renders a compact grid card with counts and time (no description)", async () => {
    render(<PostsTab pageId="page-1" />);

    expect(await screen.findByText("3")).toBeInTheDocument();
    expect(screen.getByText("1")).toBeInTheDocument();
    // Description is intentionally not shown on the grid card.
    expect(screen.queryByText("Hello Page")).not.toBeInTheDocument();
  });

  it("opens the post, shows its comments and closes on Escape", async () => {
    render(<PostsTab pageId="page-1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Open post" }));

    expect(await screen.findByText("Nice post")).toBeInTheDocument();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    // Every media kind the API returns is rendered, not just images.
    expect(document.querySelector("video")).toHaveAttribute("src", "https://vid/1.mp4");
    expect(document.querySelector("audio")).toHaveAttribute("src", "https://aud/1.mp3");

    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("a comment can be answered from the post modal", async () => {
    render(<PostsTab pageId="page-1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Open post" }));
    await screen.findByText("Nice post");

    fireEvent.click(screen.getByRole("button", { name: "Reply" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Write a reply" }), {
      target: { value: "Thanks Sara!" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send reply" }));

    await waitFor(() =>
      expect(mocked.replyToFacebookComment).toHaveBeenCalledWith(
        "page-1", "c1", "Thanks Sara!",
      ),
    );
  });
});
