import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import en from "@/lib/i18n/en";
import { apiFetch } from "@/lib/api-rag";
import ReportsPage from "./page";

const access = vi.hoisted(() => ({
  ctx: null as
    | { is_owner: boolean; permissions: string[]; role_name?: string }
    | null,
  features: undefined as Record<string, boolean> | undefined,
}));

vi.mock("@/lib/api-rag", () => ({ apiFetch: vi.fn() }));
vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ t: en, locale: "en" }),
}));
vi.mock("@/lib/permissions", () => ({
  loadWorkspaceContext: vi.fn(async () => access.ctx),
}));
vi.mock("@/lib/api-billing", () => ({
  getEntitlements: vi.fn(async () => (access.features ? { features: access.features } : null)),
}));
vi.mock("next/image", () => ({
  default: (props: Record<string, unknown>) => {
    // eslint-disable-next-line @next/next/no-img-element
    return <img alt="" {...(props as { src?: string })} />;
  },
}));
vi.mock("@/app/dashboard/issues/page", () => ({
  default: () => <div data-testid="issues-page" />,
}));
vi.mock("@/app/dashboard/reviews/issues/page", () => ({
  default: () => <div data-testid="review-tickets-page" />,
}));
vi.mock("@/components/analytics/StaffPanel", () => ({
  default: () => <div data-testid="staff-panel" />,
}));
vi.mock("@/components/analytics/StaffProfile", () => ({
  default: ({ staffId }: { staffId?: string }) => (
    <div data-testid="staff-profile">{staffId}</div>
  ),
}));

const mockedFetch = vi.mocked(apiFetch);

const REPORT = {
  id: "rep-1",
  channel_id: "ch-1",
  month: "2026-12",
  version: 2,
  status: "ready",
  has_pdf: true,
  size_bytes: 4096,
  sent_at: "2027-01-01T06:00:00Z",
  created_at: "2027-01-01T05:00:00Z",
  overview: {
    health: 73,
    grade: "fair",
    reviews: 12,
    avg_rating: 4.4,
    reply_rate: 75,
    messages: 130,
  },
};

beforeEach(() => {
  window.history.replaceState({}, "", "/dashboard/reports");
  access.ctx = null;
  access.features = undefined;
  mockedFetch.mockImplementation(async (url: unknown, options?: unknown) => {
    const path = String(url);
    if (path.includes("/reports/") && (options as { method?: string })?.method === "DELETE") {
      return undefined;
    }
    if (path.includes("/reports?limit")) return [REPORT];
    if (path.includes("/channels?limit")) {
      return {
        channels: [
          { id: "ch-1", platform: "google_reviews", status: "active", display_name: "Jubail" },
        ],
      };
    }
    return {};
  });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  window.history.replaceState({}, "", "/dashboard/reports");
});

describe("reports page", () => {
  it("shows a versioned card with the page preview, headline numbers and actions", async () => {
    render(<ReportsPage />);

    expect(await screen.findByText(/Jubail · 2026-12/)).toBeInTheDocument();
    expect(screen.getByText("v2")).toBeInTheDocument();
    expect(screen.getByText("Health 73/100")).toBeInTheDocument();
    expect(screen.getByText("★ 4.4 · 12")).toBeInTheDocument();
    expect(screen.getByText("Replied 75%")).toBeInTheDocument();
    // The card's face is the real first page rendered by the API.
    const preview = document.querySelector('img[src="/api/v1/reports/rep-1/preview"]');
    expect(preview).not.toBeNull();
    expect(screen.getByRole("link", { name: "Download" })).toHaveAttribute(
      "href",
      "/api/v1/reports/rep-1/download",
    );
  });

  it("opens the document in a dialog (inline) and closes on Escape", async () => {
    render(<ReportsPage />);
    await screen.findByText(/Jubail · 2026-12/);

    fireEvent.click(screen.getByRole("button", { name: /Preview: Jubail 2026-12/ }));

    const dialog = screen.getByRole("dialog", { name: "Report preview" });
    expect(dialog).toBeInTheDocument();
    const frame = dialog.querySelector("iframe");
    expect(frame?.getAttribute("src")).toBe("/api/v1/reports/rep-1/download?inline=true");

    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() =>
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument(),
    );
  });

  it("delete is a two-step action that calls the API", async () => {
    render(<ReportsPage />);
    await screen.findByText(/Jubail · 2026-12/);

    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(mockedFetch).not.toHaveBeenCalledWith(
      expect.stringContaining("/reports/rep-1"),
      expect.objectContaining({ method: "DELETE" }),
    );

    fireEvent.click(screen.getByRole("button", { name: "Really delete?" }));

    await waitFor(() =>
      expect(mockedFetch).toHaveBeenCalledWith(
        "/api/v1/reports/rep-1",
        expect.objectContaining({ method: "DELETE" }),
      ),
    );
  });

  it("has an honest empty state", async () => {
    mockedFetch.mockImplementation(async (url: unknown) => {
      const path = String(url);
      if (path.includes("/reports?limit")) return [];
      if (path.includes("/channels?limit")) return { channels: [] };
      return {};
    });

    render(<ReportsPage />);

    expect(await screen.findByText(/No reports yet/)).toBeInTheDocument();
  });
});

describe("reports generation dialog and filters", () => {
  it("opens the generate popup and calls generate-all for all locations", async () => {
    mockedFetch.mockImplementation(async (url: unknown, options?: unknown) => {
      const path = String(url);
      const method = (options as { method?: string })?.method;
      if (path.includes("/reports?limit")) return [REPORT];
      if (path.includes("/channels?limit")) {
        return {
          channels: [
            { id: "ch-1", platform: "google_reviews", status: "active", display_name: "Jubail" },
          ],
        };
      }
      if (path === "/api/v1/reports/generate-all" && method === "POST") return { queued: 1 };
      return {};
    });
    render(<ReportsPage />);
    await screen.findByText(/Jubail · 2026-12/);

    fireEvent.click(screen.getByRole("button", { name: "Generate report" }));
    const dialog = screen.getByRole("dialog", { name: "Generate report" });
    expect(within(dialog).getByLabelText("Locations")).toHaveValue("all");
    expect(within(dialog).getByLabelText("Month")).toBeInTheDocument();
    expect(within(dialog).getByLabelText("Language")).toHaveValue("en");
    expect(
      within(dialog).getByRole("checkbox", { name: /One PDF for all locations/ }),
    ).not.toBeChecked();

    fireEvent.click(within(dialog).getByRole("button", { name: "Generate report" }));
    await waitFor(() =>
      expect(mockedFetch).toHaveBeenCalledWith(
        "/api/v1/reports/generate-all",
        expect.objectContaining({
          method: "POST",
          body: expect.stringContaining('"language":"en"'),
        }),
      ),
    );
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: "Generate report" })).not.toBeInTheDocument(),
    );
  });

  it("generates for one location with chosen month and language", async () => {
    mockedFetch.mockImplementation(async (url: unknown, options?: unknown) => {
      const path = String(url);
      const method = (options as { method?: string })?.method;
      if (path.includes("/reports?limit")) return [REPORT];
      if (path.includes("/channels?limit")) {
        return {
          channels: [
            { id: "ch-1", platform: "google_reviews", status: "active", display_name: "Jubail" },
          ],
        };
      }
      if (path === "/api/v1/reports/generate" && method === "POST") return REPORT;
      return {};
    });
    render(<ReportsPage />);
    await screen.findByText(/Jubail · 2026-12/);

    fireEvent.click(screen.getByRole("button", { name: "Generate report" }));
    const dialog = screen.getByRole("dialog", { name: "Generate report" });
    fireEvent.change(within(dialog).getByLabelText("Locations"), {
      target: { value: "ch-1" },
    });
    fireEvent.change(within(dialog).getByLabelText("Month"), {
      target: { value: "2026-11" },
    });
    fireEvent.change(within(dialog).getByLabelText("Language"), {
      target: { value: "ar" },
    });
    // Combined-PDF option only applies when all locations are selected.
    expect(
      within(dialog).queryByRole("checkbox", { name: /One PDF for all locations/ }),
    ).not.toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Generate report" }));

    await waitFor(() =>
      expect(mockedFetch).toHaveBeenCalledWith(
        "/api/v1/reports/generate",
        expect.objectContaining({
          method: "POST",
          body: JSON.stringify({
            channel_id: "ch-1",
            month: "2026-11",
            language: "ar",
          }),
        }),
      ),
    );
  });

  it("generates one combined PDF from the same popup", async () => {
    mockedFetch.mockImplementation(async (url: unknown, options?: unknown) => {
      const path = String(url);
      const method = (options as { method?: string })?.method;
      if (path.includes("/reports?limit")) return [REPORT];
      if (path.includes("/channels?limit")) {
        return {
          channels: [
            { id: "ch-1", platform: "google_reviews", status: "active", display_name: "Jubail" },
          ],
        };
      }
      if (path === "/api/v1/reports/generate-portfolio" && method === "POST") return REPORT;
      return {};
    });
    render(<ReportsPage />);
    await screen.findByText(/Jubail · 2026-12/);

    fireEvent.click(screen.getByRole("button", { name: "Generate report" }));
    const dialog = screen.getByRole("dialog", { name: "Generate report" });
    fireEvent.click(
      within(dialog).getByRole("checkbox", { name: /One PDF for all locations/ }),
    );
    fireEvent.click(within(dialog).getByRole("button", { name: "Generate report" }));

    await waitFor(() =>
      expect(mockedFetch).toHaveBeenCalledWith(
        "/api/v1/reports/generate-portfolio",
        expect.objectContaining({ method: "POST" }),
      ),
    );
  });

  it("filters the report cards by location and month and clears filters", async () => {
    const second = {
      ...REPORT,
      id: "rep-2",
      channel_id: "ch-2",
      month: "2026-11",
      version: 1,
      overview: null,
    };
    mockedFetch.mockImplementation(async (url: unknown) => {
      const path = String(url);
      if (path.includes("/reports?limit")) return [REPORT, second];
      if (path.includes("/channels?limit")) {
        return {
          channels: [
            { id: "ch-1", platform: "google_reviews", status: "active", display_name: "Jubail" },
            { id: "ch-2", platform: "google_reviews", status: "active", display_name: "Riyadh" },
          ],
        };
      }
      return {};
    });
    render(<ReportsPage />);

    expect(await screen.findByText(/Jubail · 2026-12/)).toBeInTheDocument();
    expect(screen.getByText(/Riyadh · 2026-11/)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Location"), {
      target: { value: "ch-2" },
    });
    expect(screen.getByText(/Riyadh · 2026-11/)).toBeInTheDocument();
    expect(screen.queryByText(/Jubail · 2026-12/)).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Month"), {
      target: { value: "2026-12" },
    });
    expect(screen.getByText("No reports match these filters.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(screen.getByText(/Jubail · 2026-12/)).toBeInTheDocument();
    expect(screen.getByText(/Riyadh · 2026-11/)).toBeInTheDocument();
  });
});

describe("reports IA deep links", () => {
  it("puts the Reports tabs on the right of the header without the Sayvors logo", async () => {
    render(<ReportsPage />);
    const heading = await screen.findByRole("heading", {
      level: 1,
      name: "Reports",
    });
    const header = heading.closest("header");
    expect(header).not.toBeNull();
    expect(header!.querySelector("img")).toBeNull();
    expect(header!.className).toContain("justify-between");
    expect(
      within(header!).getByRole("tablist", { name: "Reports" }),
    ).toBeInTheDocument();
  });

  it("opens Review topics from ?section=review-topics with its monthly-report pill active", async () => {
    window.history.replaceState(
      {},
      "",
      "/dashboard/reports?tab=monthlyReport&section=review-topics",
    );
    render(<ReportsPage />);

    expect(await screen.findByTestId("issues-page")).toBeInTheDocument();
    expect(screen.getByTestId("review-tickets-page")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: en.ia.reportSections.reviewTopics }),
    ).toHaveAttribute("aria-pressed", "true");
    expect(
      screen.getByRole("tab", { name: en.ia.tabs.monthlyReport }),
    ).toHaveAttribute("aria-selected", "true");
  });

  it("opens Employee mentions and focuses a staff profile from ?section=employee-mentions&staff=", async () => {
    window.history.replaceState(
      {},
      "",
      "/dashboard/reports?tab=monthlyReport&section=employee-mentions&staff=staff-7",
    );
    render(<ReportsPage />);

    expect(await screen.findByTestId("staff-profile")).toHaveTextContent("staff-7");
    expect(screen.queryByTestId("staff-panel")).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: en.ia.reportSections.backToMentions }),
    ).toBeInTheDocument();
  });

  it("shows the staff list when employee mentions has no staff filter", async () => {
    window.history.replaceState(
      {},
      "",
      "/dashboard/reports?tab=monthlyReport&section=employee-mentions",
    );
    render(<ReportsPage />);

    expect(await screen.findByTestId("staff-panel")).toBeInTheDocument();
    expect(screen.queryByTestId("staff-profile")).not.toBeInTheDocument();
  });

  it("accepts legacy tab aliases and switches tabs while updating the URL", async () => {
    window.history.replaceState({}, "", "/dashboard/reports?tab=export");
    render(<ReportsPage />);

    expect(
      await screen.findByRole("tab", { name: en.ia.tabs.customReportsExport }),
    ).toHaveAttribute("aria-selected", "true");
    expect(
      screen.getByRole("heading", { name: en.ia.tabs.customReportsExport }),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: en.ia.tabs.historyScheduling }));
    expect(
      screen.getByRole("heading", { name: en.ia.tabs.historyScheduling }),
    ).toBeInTheDocument();
    expect(window.location.search).toContain("tab=historyScheduling");
  });

  it("returns to the monthly report overview and clears the section query", async () => {
    window.history.replaceState(
      {},
      "",
      "/dashboard/reports?tab=monthlyReport&section=review-topics",
    );
    render(<ReportsPage />);
    await screen.findByTestId("issues-page");

    fireEvent.click(
      screen.getByRole("button", { name: en.ia.reportSections.overview }),
    );
    expect(screen.queryByTestId("issues-page")).not.toBeInTheDocument();
    expect(await screen.findByText(/Jubail · 2026-12/)).toBeInTheDocument();
    expect(window.location.search).not.toContain("section=");
  });

  it("denies the section to roles below manager", async () => {
    access.ctx = {
      is_owner: false,
      permissions: ["reviews.view"],
      role_name: "Agent",
    };
    render(<ReportsPage />);

    expect(await screen.findByText(en.permissions.title)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: en.permissions.goBack })).toHaveAttribute(
      "href",
      "/dashboard",
    );
  });

  it("shows one contextual upgrade card when the package lacks reports", async () => {
    access.ctx = { is_owner: true, permissions: [], role_name: "Owner" };
    access.features = { reports: false };
    render(<ReportsPage />);

    const card = await screen.findByRole("status", { name: en.ia.upgradeTitle });
    expect(card).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: en.ia.seePlans })).toHaveLength(1);
    expect(screen.queryByText(/Jubail · 2026-12/)).not.toBeInTheDocument();
  });

  it("stays available to Managers when reports is enabled", async () => {
    access.ctx = { is_owner: false, permissions: [], role_name: "Branch Manager" };
    access.features = { reports: true };
    render(<ReportsPage />);

    expect(await screen.findByText(/Jubail · 2026-12/)).toBeInTheDocument();
    expect(screen.queryByRole("status", { name: en.ia.upgradeTitle })).not.toBeInTheDocument();
  });
});
