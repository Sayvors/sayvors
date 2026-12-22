import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  useParams: () => ({ token: "tok-public-123" }),
}));

import PublicReviewLandingPage from "./page";

const LANDING = {
  business_name: "Aster Coffee",
  location: "Olaya St, Riyadh",
  category: "Coffee shop",
  image_url: "https://cdn.example.com/aster.jpg",
};

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function mockApi(overrides: {
  landingStatus?: number;
  ratingFail?: boolean;
  feedbackFail?: boolean;
} = {}) {
  const fetchMock = vi.fn(
    async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/review-landing/tok-public-123")) {
        return jsonResponse(LANDING, overrides.landingStatus ?? 200);
      }
      if (url.endsWith("/rating")) {
        if (overrides.ratingFail) return jsonResponse({ detail: "nope" }, 500);
        const body = JSON.parse(String(init?.body ?? "{}")) as { rating: number };
        if (body.rating <= 2) {
          return jsonResponse({
            mode: "feedback",
            suggestions: [],
            google_review_url: null,
          });
        }
        return jsonResponse({
          mode: "google",
          suggestions: [
            { tag: "Warm & personal", text: "Lovely visit to Aster Coffee." },
            { tag: "Short & sweet", text: "Highly recommend Aster Coffee." },
            { tag: "Highlight the service", text: "The team was wonderful." },
          ],
          google_review_url:
            "https://search.google.com/local/writereview?placeid=ChIJaster",
        });
      }
      if (url.endsWith("/feedback")) {
        if (overrides.feedbackFail) return jsonResponse({ detail: "down" }, 503);
        return jsonResponse({ status: "received" });
      }
      return jsonResponse({ detail: "not found" }, 404);
    },
  );
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

beforeEach(() => {
  vi.clearAllMocks();
  Object.defineProperty(navigator, "clipboard", {
    value: { writeText: vi.fn().mockResolvedValue(undefined) },
    configurable: true,
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Sayvors public review landing page", () => {
  it("renders location details and flows 4-star ratings to starter lines and Google", async () => {
    const fetchMock = mockApi();
    render(<PublicReviewLandingPage />);

    expect(await screen.findByText("Aster Coffee")).toBeInTheDocument();
    expect(screen.queryByLabelText("Your name (optional)")).not.toBeInTheDocument();
    expect(screen.getByText("Olaya St, Riyadh")).toBeInTheDocument();
    expect(screen.getByText("Coffee shop")).toBeInTheDocument();
    expect(screen.getByAltText("Aster Coffee location photo")).toHaveAttribute(
      "src",
      "https://cdn.example.com/aster.jpg",
    );

    fireEvent.click(screen.getByRole("radio", { name: "4 stars" }));
    expect(
      await screen.findByText("Four stars — glad you enjoyed it."),
    ).toBeInTheDocument();
    expect(screen.getByText("Lovely visit to Aster Coffee.")).toBeInTheDocument();
    const google = screen.getByRole("link", { name: /continue to google/i });
    expect(google.getAttribute("href")).toContain(
      "/api/v1/review-landing/tok-public-123/google",
    );
    expect(google).toHaveAttribute("target", "_blank");

    fireEvent.click(
      screen.getByRole("button", { name: /lovely visit to aster coffee/i }),
    );
    await waitFor(() => {
      expect(navigator.clipboard.writeText).toHaveBeenCalledWith(
        "Lovely visit to Aster Coffee.",
      );
    });
    expect(
      screen.getByRole("button", { name: /lovely visit to aster coffee/i }),
    ).toHaveAttribute("aria-pressed", "true");

    const ratingCall = fetchMock.mock.calls.find(([input]) =>
      String(input).endsWith("/rating"),
    );
    expect(JSON.parse(String(ratingCall?.[1]?.body))).toEqual({ rating: 4 });
  });

  it("flows 2-star ratings to private feedback and stores it without a Google link", async () => {
    const fetchMock = mockApi();
    render(<PublicReviewLandingPage />);
    await screen.findByText("Aster Coffee");

    fireEvent.click(screen.getByRole("radio", { name: "2 stars" }));
    expect(
      await screen.findByRole("heading", { name: "Sorry it wasn't better." }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: /continue to google/i }),
    ).not.toBeInTheDocument();

    const textarea = screen.getByLabelText("What could we do better?");
    fireEvent.change(textarea, {
      target: { value: "The coffee was cold when it arrived." },
    });
    fireEvent.click(screen.getByRole("button", { name: /send private feedback/i }));

    expect(
      await screen.findByText("Thank you for being honest."),
    ).toBeInTheDocument();
    const feedbackCall = fetchMock.mock.calls.find(([input]) =>
      String(input).endsWith("/feedback"),
    );
    expect(JSON.parse(String(feedbackCall?.[1]?.body))).toEqual({
      rating: 2,
      message: "The coffee was cold when it arrived.",
    });
  });

  it("validates feedback locally, preserves text on server failure, and allows rating reset", async () => {
    mockApi({ feedbackFail: true });
    render(<PublicReviewLandingPage />);
    await screen.findByText("Aster Coffee");

    fireEvent.click(screen.getByRole("radio", { name: "1 star" }));
    await screen.findByText("That's not the visit we wanted.");
    fireEvent.click(screen.getByRole("button", { name: /send private feedback/i }));
    expect(
      await screen.findByText(
        "Add a few words so the team knows what happened.",
      ),
    ).toBeInTheDocument();

    const textarea = screen.getByLabelText("What could we do better?");
    fireEvent.change(textarea, {
      target: { value: "I waited over thirty minutes for a table." },
    });
    fireEvent.click(screen.getByRole("button", { name: /send private feedback/i }));
    expect(
      await screen.findByText("Couldn't send your feedback. Please try again."),
    ).toBeInTheDocument();
    expect(textarea).toHaveValue("I waited over thirty minutes for a table.");

    fireEvent.click(
      screen.getByRole("button", { name: "Choose another rating" }),
    );
    await waitFor(() => {
      expect(
        screen.getByRole("radio", { name: "1 star" }),
      ).toHaveAttribute("aria-checked", "false");
    });
  });

  it("uses the per-visitor session token returned by a share link", async () => {
    const fetchMock = vi.fn(
      async (input: RequestInfo | URL, _init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/api/v1/review-landing/tok-public-123")) {
          return jsonResponse({ ...LANDING, session_token: "tok-session-456" });
        }
        if (url.endsWith("/api/v1/review-landing/tok-session-456/rating")) {
          return jsonResponse({
            mode: "google",
            suggestions: [{ tag: "Warm & personal", text: "Lovely visit to Aster Coffee." }],
            google_review_url:
              "https://search.google.com/local/writereview?placeid=ChIJaster",
          });
        }
        return jsonResponse({ detail: "not found" }, 404);
      },
    );
    vi.stubGlobal("fetch", fetchMock);
    render(<PublicReviewLandingPage />);
    await screen.findByText("Aster Coffee");

    const nameInput = screen.getByLabelText("Your name (optional)");
    fireEvent.change(nameInput, { target: { value: "  Sara  " } });

    fireEvent.click(screen.getByRole("radio", { name: "5 stars" }));
    const google = await screen.findByRole("link", {
      name: /continue to google/i,
    });
    expect(google.getAttribute("href")).toContain(
      "/api/v1/review-landing/tok-session-456/google",
    );
    const ratingCall = fetchMock.mock.calls.find(([input]) =>
      String(input).endsWith("/tok-session-456/rating"),
    );
    expect(ratingCall).toBeTruthy();
    expect(JSON.parse(String(ratingCall?.[1]?.body))).toEqual({
      rating: 5,
      name: "Sara",
    });
  });

  it("shows a calm unavailable state for unknown links", async () => {
    mockApi({ landingStatus: 404 });
    render(<PublicReviewLandingPage />);
    expect(
      await screen.findByText("This review link isn't available"),
    ).toBeInTheDocument();
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
  });

  it("recovers from a rating network failure", async () => {
    mockApi({ ratingFail: true });
    render(<PublicReviewLandingPage />);
    await screen.findByText("Aster Coffee");
    fireEvent.click(screen.getByRole("radio", { name: "5 stars" }));
    expect(
      await screen.findByText("Couldn't save your rating. Please try again."),
    ).toBeInTheDocument();
  });
});
