import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import en from "@/lib/i18n/en";
import { apiFetch } from "@/lib/api-rag";
import ReportsPage from "./page";

vi.mock("@/lib/api-rag", () => ({ apiFetch: vi.fn() }));
vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ t: en, locale: "en" }),
}));

const mockedFetch = vi.mocked(apiFetch);

const REPORT = {
  id: "rep-1",
  channel_id: "ch-1",
  month: "2026-12",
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
  mockedFetch.mockImplementation(async (url: unknown) => {
    const path = String(url);
    if (path.includes("/reports?limit")) return [REPORT];
    if (path.includes("/channels?limit")) {
      return { channels: [{ id: "ch-1", platform: "google_reviews", status: "active", display_name: "Jubail" }] };
    }
    return {};
  });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("reports page", () => {
  it("shows each report's headline numbers from its stored snapshot", async () => {
    render(<ReportsPage />);

    expect(await screen.findByText(/Jubail · 2026-12/)).toBeInTheDocument();
    expect(screen.getByText("Health 73/100")).toBeInTheDocument();
    expect(screen.getByText("★ 4.4 · 12")).toBeInTheDocument();
    expect(screen.getByText("Replied 75%")).toBeInTheDocument();
    expect(screen.getByText("Msgs 130")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Download" })).toHaveAttribute(
      "href",
      "/api/v1/reports/rep-1/download",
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
