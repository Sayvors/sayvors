import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import en from "@/lib/i18n/en";
import { apiFetch } from "@/lib/api-rag";
import ReportsPage from "./page";

vi.mock("@/lib/api-rag", () => ({ apiFetch: vi.fn() }));
vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ t: en, locale: "en" }),
}));
vi.mock("next/image", () => ({
  default: (props: Record<string, unknown>) => {
    // eslint-disable-next-line @next/next/no-img-element
    return <img alt="" {...(props as { src?: string })} />;
  },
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
