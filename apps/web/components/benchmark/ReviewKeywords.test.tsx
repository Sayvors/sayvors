import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import ReviewKeywords from "./ReviewKeywords";
import { useI18n } from "@/lib/i18n/I18nProvider";
import en from "@/lib/i18n/en";
import ar from "@/lib/i18n/ar";
import type { ReviewThemeCell, ReviewThemesResponse } from "@/lib/api-benchmark";

vi.mock("@/lib/i18n/I18nProvider", async () => {
  const actual = await vi.importActual<typeof import("@/lib/i18n/I18nProvider")>(
    "@/lib/i18n/I18nProvider",
  );
  return { ...actual, useI18n: vi.fn(actual.useI18n) };
});

function cell(
  mentions: number,
  sampleSize: number,
  positive = mentions,
  neutral = 0,
  negative = 0,
): ReviewThemeCell {
  return {
    mentions,
    sample_size: sampleSize,
    percentage: sampleSize ? (mentions / sampleSize) * 100 : 0,
    positive,
    neutral,
    negative,
    quotes: [],
  };
}

const readyData: ReviewThemesResponse = {
  subjects: [
    { key: "own:mine", name: "My Branch", kind: "own", status: "ready", sample_size: 5, sample_hash: "a", analyzed_at: null, retry_after_seconds: 0 },
    { key: "saved:peer1", name: "Peer One", kind: "saved", status: "ready", sample_size: 20, sample_hash: "b", analyzed_at: null, retry_after_seconds: 0 },
    { key: "saved:zero", name: "Quiet Place", kind: "saved", status: "ready", sample_size: 0, sample_hash: "c", analyzed_at: null, retry_after_seconds: 0 },
  ],
  rows: [
    {
      key: "friendly", label: "Friendly service", sentiment: "positive",
      cells: { "own:mine": cell(2, 5), "saved:peer1": cell(4, 20) },
    },
    {
      key: "wait", label: "Long wait", sentiment: "negative",
      cells: { "own:mine": cell(1, 5), "saved:peer1": cell(2, 20) },
    },
    {
      key: "value", label: "Good value", sentiment: "mixed",
      cells: { "saved:peer1": cell(2, 20) },
    },
  ],
};

function renderKeywords(overrides: Partial<React.ComponentProps<typeof ReviewKeywords>> = {}) {
  return render(
    <ReviewKeywords
      data={readyData}
      mainKey="own:mine"
      loading={false}
      fetching={false}
      error={null}
      onRetry={vi.fn()}
      {...overrides}
    />,
  );
}

function card(name: string): HTMLElement {
  return screen.getByRole("article", { name });
}

beforeEach(() => {
  vi.mocked(useI18n).mockReturnValue({ locale: "en", dir: "ltr", t: en, setLocale: vi.fn() });
});

describe("ReviewKeywords per location", () => {
  it("shows each location's own keywords without cross-location zero rows", () => {
    renderKeywords();

    expect(screen.getByRole("heading", { name: "Review keywords" })).toBeInTheDocument();
    expect(within(card("My Branch")).getByText("Friendly service")).toBeInTheDocument();
    expect(within(card("My Branch")).getByText("Long wait")).toBeInTheDocument();
    expect(within(card("My Branch")).queryByText("Good value")).not.toBeInTheDocument();

    expect(within(card("Peer One")).getByText("Friendly service")).toBeInTheDocument();
    expect(within(card("Peer One")).getByText("Good value")).toBeInTheDocument();

    expect(within(card("Quiet Place")).getByText("No reviews in this period.")).toBeInTheDocument();
    expect(screen.queryByText(/reviews mention this/)).not.toBeInTheDocument();
    expect(screen.queryByText(/reviews considered/)).not.toBeInTheDocument();
  });

  it("draws positive, neutral and negative sentiment bars", () => {
    renderKeywords({
      data: {
        subjects: [readyData.subjects[0]],
        rows: [{
          key: "mix", label: "Mixed topic", sentiment: "mixed",
          cells: { "own:mine": cell(4, 10, 2, 1, 1) },
        }],
      },
    });

    const chart = within(card("My Branch")).getByRole("img", {
      name: "Mixed topic: 50% Positive, 25% Neutral, 25% Negative",
    });
    expect(chart.querySelector('[data-segment="positive"]')).toHaveStyle({ width: "50%" });
    expect(chart.querySelector('[data-segment="neutral"]')).toHaveStyle({ width: "25%" });
    expect(chart.querySelector('[data-segment="negative"]')).toHaveStyle({ width: "25%" });
    expect(within(card("My Branch")).queryByText("0%")).not.toBeInTheDocument();
    expect(within(card("My Branch")).queryByText("100%")).not.toBeInTheDocument();
  });

  it("does not render review text or a review-examples action", () => {
    renderKeywords();

    expect(screen.queryByRole("button", { name: /review examples/i })).not.toBeInTheDocument();
    expect(screen.queryByText(/staff were kind/i)).not.toBeInTheDocument();
  });

  it("uses each location's own sentiment for the same keyword", () => {
    const negativePeer = cell(4, 20, 0, 0, 4);
    renderKeywords({
      data: {
        ...readyData,
        rows: [{
          ...readyData.rows[0],
          cells: { ...readyData.rows[0].cells, "saved:peer1": negativePeer },
        }],
      },
    });

    expect(
      within(card("My Branch")).getByRole("img", { name: /Friendly service: 100% Positive, 0% Neutral, 0% Negative/ }),
    ).toBeInTheDocument();
    expect(
      within(card("Peer One")).getByRole("img", { name: /Friendly service: 0% Positive, 0% Neutral, 100% Negative/ }),
    ).toBeInTheDocument();
  });

  it("marks a saved main selection as Selected business rather than Your branch", () => {
    renderKeywords({ mainKey: "saved:peer1" });

    expect(within(card("Peer One")).getByText("Selected business")).toBeInTheDocument();
    expect(screen.queryByText("Your branch")).not.toBeInTheDocument();
  });

  it("shows a distinct empty keyword state for a location with reviews", () => {
    renderKeywords({
      data: {
        subjects: [readyData.subjects[1]],
        rows: [],
      },
    });

    expect(within(card("Peer One")).getByText("No repeated keywords in this period.")).toBeInTheDocument();
    expect(screen.queryByText("No reviews in this period.")).not.toBeInTheDocument();
  });

  it("keeps ready keywords visible while a peer is pending", () => {
    renderKeywords({
      data: {
        subjects: [readyData.subjects[0], { ...readyData.subjects[1], status: "pending" }],
        rows: [readyData.rows[0]],
      },
    });

    expect(screen.getByText(/Analyzing review keywords for 1 business/)).toBeInTheDocument();
    expect(within(card("My Branch")).getByText("Friendly service")).toBeInTheDocument();
    expect(within(card("Peer One")).getByText("Analyzing…")).toBeInTheDocument();
  });

  it("bounds a long keyword list and can expand it", () => {
    const many = Array.from({ length: 9 }, (_, index) => ({
      key: `k${index}`,
      label: `Keyword ${index}`,
      sentiment: "positive" as const,
      cells: { "own:mine": cell(1, 5) },
    }));
    renderKeywords({ data: { subjects: [readyData.subjects[0]], rows: many } });

    expect(within(card("My Branch")).queryByText("Keyword 8")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Show all keywords" }));
    expect(within(card("My Branch")).getByText("Keyword 8")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Show fewer keywords" }));
    expect(within(card("My Branch")).queryByText("Keyword 8")).not.toBeInTheDocument();
  });
});

describe("ReviewKeywords states", () => {
  it("shows a loader on the initial request", () => {
    renderKeywords({ data: undefined, loading: true });

    expect(screen.getByRole("status", { name: "Loading review keywords…" })).toBeInTheDocument();
  });

  it("distinguishes ready zero keywords from an unavailable review period", () => {
    const { rerender } = renderKeywords({
      data: { subjects: [readyData.subjects[0]], rows: [] },
    });
    expect(screen.getByText("No repeated keywords in this period.")).toBeInTheDocument();

    rerender(
      <ReviewKeywords
        data={{
          subjects: [{ ...readyData.subjects[0], status: "unavailable", sample_size: 0 }],
          rows: [],
        }}
        mainKey="own:mine"
        loading={false}
        fetching={false}
        error={null}
        onRetry={vi.fn()}
      />,
    );
    expect(screen.getByText("No review data for this period.")).toBeInTheDocument();
    expect(screen.queryByText("No repeated keywords in this period.")).not.toBeInTheDocument();
  });

  it("shows per-subject errors with retry", () => {
    const onRetry = vi.fn();
    renderKeywords({
      data: {
        subjects: [readyData.subjects[0], { ...readyData.subjects[1], status: "error" }],
        rows: [readyData.rows[0]],
      },
      onRetry,
    });

    expect(screen.getByText("Keyword analysis failed.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry Peer One" }));
    expect(onRetry).toHaveBeenCalledOnce();
  });

  it("disables retry until the server cooldown reaches zero", () => {
    vi.useFakeTimers();
    try {
      const onRetry = vi.fn();
      renderKeywords({
        data: {
          subjects: [readyData.subjects[0], { ...readyData.subjects[1], status: "error", retry_after_seconds: 2 }],
          rows: [readyData.rows[0]],
        },
        onRetry,
      });

      const retry = screen.getByRole("button", { name: "Retry Peer One" });
      expect(retry).toBeDisabled();
      expect(screen.getAllByText("Retry available in 2 seconds").length).toBeGreaterThan(0);

      act(() => vi.advanceTimersByTime(2000));
      expect(retry).toBeEnabled();
      fireEvent.click(retry);
      expect(onRetry).toHaveBeenCalledOnce();
    } finally {
      vi.useRealTimers();
    }
  });

  it("shows a whole-request error alert with retry", () => {
    const onRetry = vi.fn();
    renderKeywords({ data: undefined, error: new Error("offline"), onRetry });

    expect(screen.getByRole("alert")).toHaveTextContent("Could not load review keywords.");
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(onRetry).toHaveBeenCalledOnce();
  });

  it("keeps cached keywords while a background refresh is running", () => {
    renderKeywords({ fetching: true });

    expect(screen.getByText("Refreshing…")).toBeInTheDocument();
    expect(within(card("My Branch")).getByText("Friendly service")).toBeInTheDocument();
  });

  it("uses Arabic copy without review text", () => {
    vi.mocked(useI18n).mockReturnValue({ locale: "ar", dir: "rtl", t: ar, setLocale: vi.fn() });
    renderKeywords({
      data: {
        subjects: [{ ...readyData.subjects[0], name: "فرعي" }],
        rows: [{
          key: "kind", label: "خدمة ممتازة", sentiment: "positive",
          cells: { "own:mine": cell(1, 10) },
        }],
      },
    });

    expect(within(card("فرعي")).getByText("خدمة ممتازة")).toBeInTheDocument();
    expect(
      within(card("فرعي")).getByRole("img", {
        name: /خدمة ممتازة: 100% إيجابي, 0% محايد, 0% سلبي/,
      }),
    ).toBeInTheDocument();
  });
});
