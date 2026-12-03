import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";

const mutations = vi.hoisted(() => ({
  refresh: vi.fn(),
  update: vi.fn(),
  updateProblem: vi.fn(),
}));

vi.mock("@tanstack/react-query", () => ({
  useQuery: vi.fn(),
}));

vi.mock("@/lib/mutation-hooks", () => ({
  useRefreshIssues: () => ({ mutateAsync: mutations.refresh, isPending: false }),
  useUpdateIssue: () => ({ mutateAsync: mutations.update }),
  useUpdateProblemIssue: () => ({ mutateAsync: mutations.updateProblem }),
}));

vi.mock("@/lib/i18n/I18nProvider", async () => {
  const actual = await vi.importActual<typeof import("@/lib/i18n/I18nProvider")>(
    "@/lib/i18n/I18nProvider",
  );
  const en = await vi.importActual<typeof import("@/lib/i18n/en")>("@/lib/i18n/en");
  return { ...actual, useI18n: () => ({ locale: "en", dir: "ltr", t: en.default }) };
});

import { useQuery } from "@tanstack/react-query";
import IssuesPage from "./page";

const issue = (id: string, label: string) => ({
  id,
  subject_label: label,
  status: "open",
  avg_rating: 2.1,
  review_count: 3,
  negative_count: 3,
  title: "Slow service",
  evidence: [],
  resolution_note: null,
  channel_name: "Al Malqa",
});

function mockQueries({
  selected = "all",
  error = false,
}: { selected?: string; error?: boolean } = {}) {
  vi.mocked(useQuery).mockImplementation((options: { queryKey: readonly unknown[] }) => {
    const key = options.queryKey.join(":");
    if (key === "issues:channels") {
      return { data: [{ id: "c1", name: "Al Malqa" }], isPending: false } as never;
    }
    if (key.startsWith("issues:list")) {
      return {
        data: {
          items: [issue("i1", selected === "all" ? "Slow service" : "Branch issue")],
          problem_items: [],
          held_out: { total: 1, reviewable: 1, reviews: 3 },
        },
        isPending: false,
        isError: error,
        error: error ? new Error("backend down") : null,
      } as never;
    }
    throw new Error(`unexpected query ${key}`);
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  mutations.refresh.mockResolvedValue({ created: 1, updated: 0 });
  mutations.update.mockResolvedValue(issue("i1", "Slow service"));
  mutations.updateProblem.mockResolvedValue(undefined);
  mockQueries();
});

describe("IssuesPage on TanStack Query", () => {
  it("renders cached issues on mount", () => {
    render(<IssuesPage />);
    expect(screen.getByText("Slow service", { selector: "h3" })).toBeInTheDocument();
  });

  it("refreshes through the mutation hook", async () => {
    render(<IssuesPage />);
    fireEvent.click(screen.getAllByRole("button", { name: "Re-check reviews" })[0]);
    await waitFor(() => expect(mutations.refresh).toHaveBeenCalledWith(null));
  });

  it("updates an issue through the mutation hook", async () => {
    render(<IssuesPage />);
    fireEvent.click(screen.getByRole("button", { name: "Start" }));
    await waitFor(() =>
      expect(mutations.update).toHaveBeenCalledWith({
        id: "i1",
        patch: { status: "in_progress" },
      }),
    );
  });

  it("shows the query error with the backend message", () => {
    mockQueries({ error: true });
    render(<IssuesPage />);
    expect(screen.getByText("backend down")).toBeInTheDocument();
  });
});
