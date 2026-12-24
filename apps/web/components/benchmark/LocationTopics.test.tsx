import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReviewTopicsResponse } from "@/lib/api-benchmark";

const api = vi.hoisted(() => ({
  addFocusedKeyword: vi.fn(),
  fetchFocusedKeywords: vi.fn(),
}));

const query = vi.hoisted(() => ({
  invalidateQueries: vi.fn(),
}));

vi.mock("@/lib/api-benchmark", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api-benchmark")>();
  return { ...actual, ...api };
});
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
import LocationTopics from "./LocationTopics";

const data: ReviewTopicsResponse = {
  window_days: 90,
  window_label: "Last 90 days",
  subjects: [
    {
      key: "saved:peer",
      name: "Peer Cafe",
      kind: "saved",
      status: "ready",
      sample_size: 10,
      topics: [
        {
          id: "t1",
          keyword: "parking",
          total: 4,
          positive: 3,
          neutral: 1,
          negative: 0,
        },
      ],
    },
  ],
};

function mockTracked(
  keywords: { id: string; keyword: string }[],
  options: { benchmarking?: boolean; isOwner?: boolean } = {},
) {
  vi.mocked(useQuery).mockImplementation((queryOptions: { queryKey: readonly unknown[] }) => {
    const key = queryOptions.queryKey.join(":");
    if (key === "billing:entitlements") {
      return {
        data: { features: { benchmarking: options.benchmarking ?? true } },
        isPending: false,
        isSuccess: true,
        isError: false,
        refetch: vi.fn(),
      } as never;
    }
    if (key === "team:context") {
      return {
        data: {
          is_owner: options.isOwner ?? true,
          permissions: [],
          channel_overrides: {},
        },
        isPending: false,
        isSuccess: true,
        isError: false,
        refetch: vi.fn(),
      } as never;
    }
    return {
      data: keywords.map((item) => ({
        ...item,
        created_at: null,
        updated_at: null,
      })),
      isPending: false,
      isSuccess: true,
      isError: false,
      refetch: vi.fn(),
    } as never;
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  query.invalidateQueries.mockResolvedValue(undefined);
  api.addFocusedKeyword.mockResolvedValue({
    id: "k1",
    keyword: "parking",
    created_at: null,
    updated_at: null,
  });
  mockTracked([]);
});

describe("LocationTopics focused-keyword button", () => {
  it("adds a Google topic to the radar", async () => {
    render(
      <LocationTopics
        data={data}
        mainKey="saved:peer"
        loading={false}
        fetching={false}
        error={null}
        onRetry={vi.fn()}
        embedded
      />,
    );

    fireEvent.click(
      screen.getByRole("button", { name: 'Add "parking" to focused keywords' }),
    );

    await waitFor(() => expect(api.addFocusedKeyword).toHaveBeenCalledWith("parking"));
    await waitFor(() =>
      expect(query.invalidateQueries).toHaveBeenCalledWith({
        queryKey: ["benchmark", "focused-keywords"],
      }),
    );
  });

  it("hides focused-keyword actions when the plan lacks benchmarking", () => {
    mockTracked([], { benchmarking: false });
    render(
      <LocationTopics
        data={data}
        mainKey="saved:peer"
        loading={false}
        fetching={false}
        error={null}
        onRetry={vi.fn()}
        embedded
      />,
    );
    expect(
      screen.queryByRole("button", { name: 'Add "parking" to focused keywords' }),
    ).not.toBeInTheDocument();
    const call = vi
      .mocked(useQuery)
      .mock.calls.find(
        ([queryOptions]) =>
          (queryOptions as { queryKey: readonly unknown[] }).queryKey.join(":") ===
          "benchmark:focused-keywords",
      );
    expect((call?.[0] as { enabled?: boolean }).enabled).toBe(false);
  });

  it("marks an already-tracked topic as added and disables the button", () => {
    mockTracked([{ id: "k1", keyword: "parking" }]);
    render(
      <LocationTopics
        data={data}
        mainKey="saved:peer"
        loading={false}
        fetching={false}
        error={null}
        onRetry={vi.fn()}
        embedded
      />,
    );

    const button = screen.getByRole("button", {
      name: '"parking" is on your radar',
    });
    expect(button).toBeDisabled();
  });
});
