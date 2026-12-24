import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

const api = vi.hoisted(() => ({
  addFocusedKeyword: vi.fn(),
  fetchFocusedAvailableTopics: vi.fn(),
  fetchFocusedKeywordInsights: vi.fn(),
  fetchFocusedKeywords: vi.fn(),
  removeFocusedKeyword: vi.fn(),
}));

const query = vi.hoisted(() => ({
  invalidateQueries: vi.fn(),
  refetch: vi.fn(),
}));

vi.mock("@/lib/api-benchmark", () => api);
vi.mock("@/lib/api-billing", () => ({ getEntitlements: vi.fn() }));

vi.mock("@tanstack/react-query", () => ({
  useQuery: vi.fn(),
  useQueryClient: () => ({ invalidateQueries: query.invalidateQueries }),
}));

vi.mock("@/lib/i18n/I18nProvider", async () => {
  const actual = await vi.importActual<typeof import("@/lib/i18n/I18nProvider")>(
    "@/lib/i18n/I18nProvider",
  );
  const en = await vi.importActual<typeof import("@/lib/i18n/en")>("@/lib/i18n/en");
  return { ...actual, useI18n: () => ({ locale: "en", dir: "ltr", t: en.default }) };
});

import { useQuery } from "@tanstack/react-query";
import FocusedKeywords from "./FocusedKeywords";

interface Keyword {
  id: string;
  keyword: string;
  created_at: string | null;
  updated_at: string | null;
}

interface Insight {
  keyword: string;
  total: number;
  positive: number;
  neutral: number;
  negative: number;
  locations: number;
}

function keyword(value: string, id = `id-${value}`): Keyword {
  return { id, keyword: value, created_at: null, updated_at: null };
}

function insight(over: Partial<Insight> & { keyword: string }): Insight {
  return { total: 0, positive: 0, neutral: 0, negative: 0, locations: 0, ...over };
}

function mockQueries({
  keywords,
  insights = [],
  available = [],
  pending = false,
  entitlementsFeatures = { benchmarking: true },
  teamContext = { is_owner: true, permissions: [], channel_overrides: {} },
}: {
  keywords: Keyword[];
  insights?: Insight[];
  available?: { keyword: string; total: number; locations: number }[];
  pending?: boolean;
  entitlementsFeatures?: Record<string, boolean>;
  teamContext?: { is_owner: boolean; permissions: string[]; channel_overrides: Record<string, string> };
}) {
  vi.mocked(useQuery).mockImplementation((options: { queryKey: readonly unknown[] }) => {
    const key = options.queryKey.join(":");
    if (key === "billing:entitlements") {
      return {
        data: { features: entitlementsFeatures },
        isPending: false,
        isSuccess: true,
        isError: false,
        refetch: query.refetch,
      } as never;
    }
    if (key === "team:context") {
      return {
        data: teamContext,
        isPending: false,
        isSuccess: true,
        isError: false,
        refetch: query.refetch,
      } as never;
    }
    if (key === "benchmark:focused-keywords") {
      return {
        data: keywords,
        isPending: pending,
        isSuccess: !pending,
        isError: false,
        refetch: query.refetch,
      } as never;
    }
    if (key === "benchmark:focused-keywords:insights") {
      return {
        data: insights,
        isPending: false,
        isSuccess: true,
        isError: false,
        refetch: query.refetch,
      } as never;
    }
    if (key === "benchmark:focused-keywords:available") {
      return {
        data: available,
        isPending: false,
        isSuccess: true,
        isError: false,
        refetch: query.refetch,
      } as never;
    }
    if (key.startsWith("benchmark:topic-labels")) {
      // Disabled in the English test locale; no labels needed.
      return {
        data: undefined,
        isPending: false,
        isSuccess: false,
        isError: false,
        refetch: query.refetch,
      } as never;
    }
    throw new Error(`unexpected query key ${key}`);
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  query.invalidateQueries.mockResolvedValue(undefined);
  query.refetch.mockResolvedValue(undefined);
  api.addFocusedKeyword.mockResolvedValue(keyword("parking"));
  api.removeFocusedKeyword.mockResolvedValue({ deleted: true });
});

describe("FocusedKeywords", () => {
  it("shows the positive/neutral/negative split per keyword", () => {
    mockQueries({
      keywords: [keyword("parking")],
      insights: [
        insight({ keyword: "parking", total: 15, positive: 9, neutral: 4, negative: 2, locations: 2 }),
      ],
    });
    render(<FocusedKeywords />);

    expect(screen.getByText("parking")).toBeInTheDocument();
    expect(screen.getByText(/15 reviews/)).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "Positive 9, Neutral 4, Negative 2" })).toBeInTheDocument();
    expect(screen.getByText("Positive 9")).toBeInTheDocument();
    expect(screen.getByText("Neutral 4")).toBeInTheDocument();
    expect(screen.getByText("Negative 2")).toBeInTheDocument();
  });

  it("distinguishes a tracked topic that has not been scraped yet", () => {
    mockQueries({
      keywords: [keyword("shawarma")],
      insights: [insight({ keyword: "shawarma" })],
    });
    render(<FocusedKeywords />);

    expect(screen.getByText("Not in your scraped topics yet")).toBeInTheDocument();
  });

  it("shows the first-use empty state when nothing is tracked", () => {
    mockQueries({ keywords: [] });
    render(<FocusedKeywords />);

    expect(screen.getByText("No focused keywords yet")).toBeInTheDocument();
  });

  it("adds a typed topic and refreshes the radar", async () => {
    mockQueries({ keywords: [] });
    render(<FocusedKeywords />);

    fireEvent.change(screen.getByLabelText("Add a Google topic"), {
      target: { value: "parking" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add topic" }));

    await waitFor(() => expect(api.addFocusedKeyword).toHaveBeenCalledWith("parking"));
    await waitFor(() =>
      expect(query.invalidateQueries).toHaveBeenCalledWith({
        queryKey: ["benchmark", "focused-keywords"],
      }),
    );
  });

  it("adds a scraped topic from the suggestion strip", async () => {
    mockQueries({
      keywords: [],
      available: [{ keyword: "service", total: 12, locations: 3 }],
    });
    render(<FocusedKeywords />);

    fireEvent.click(screen.getByRole("button", { name: "service" }));
    await waitFor(() => expect(api.addFocusedKeyword).toHaveBeenCalledWith("service"));
  });

  it("hides add and remove controls in read-only mode", () => {
    mockQueries({
      keywords: [keyword("parking", "k1")],
      insights: [insight({ keyword: "parking", total: 5, positive: 5 })],
    });
    render(<FocusedKeywords readOnly />);

    expect(screen.queryByLabelText("Add a Google topic")).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Remove parking" }),
    ).not.toBeInTheDocument();
    expect(screen.getByText("parking")).toBeInTheDocument();
  });

  it("does not fetch when the plan lacks the benchmarking feature", () => {
    mockQueries({
      keywords: [],
      entitlementsFeatures: { benchmarking: false },
    });
    const { container } = render(<FocusedKeywords />);
    expect(container).toBeEmptyDOMElement();
    const call = vi
      .mocked(useQuery)
      .mock.calls.find(
        ([options]) =>
          (options as { queryKey: readonly unknown[] }).queryKey.join(":") ===
          "benchmark:focused-keywords",
      );
    expect((call?.[0] as { enabled?: boolean }).enabled).toBe(false);
  });

  it("does not fetch when the role lacks benchmark.view", () => {
    mockQueries({
      keywords: [],
      teamContext: { is_owner: false, permissions: [], channel_overrides: {} },
    });
    const { container } = render(<FocusedKeywords />);
    expect(container).toBeEmptyDOMElement();
  });

  it("removes a tracked topic", async () => {
    mockQueries({
      keywords: [keyword("parking", "k1")],
      insights: [insight({ keyword: "parking", total: 5, positive: 5 })],
    });
    render(<FocusedKeywords />);

    fireEvent.click(screen.getByRole("button", { name: "Remove parking" }));
    await waitFor(() => expect(api.removeFocusedKeyword).toHaveBeenCalledWith("k1"));
  });
});
