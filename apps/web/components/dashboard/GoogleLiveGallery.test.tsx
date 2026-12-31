import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { ComponentProps } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import en from "@/lib/i18n/en";

const api = vi.hoisted(() => ({ apiFetch: vi.fn() }));

vi.mock("next/link", () => ({
  default: ({ href, children, ...props }: ComponentProps<"a">) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));
vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ t: en, locale: "en" }),
}));
vi.mock("@/lib/api-rag", () => ({ apiFetch: api.apiFetch }));
vi.mock("@/components/LogoLoader", () => ({
  default: () => <div data-testid="logo-loader" />,
}));

import GoogleLiveGallery from "./GoogleLiveGallery";

function makeMedia(count: number) {
  return Array.from({ length: count }, (_, i) => ({
    name: `media/${i + 1}`,
    category: "ADDITIONAL",
    mediaFormat: "PHOTO",
    googleUrl: `https://example.com/${i + 1}.jpg`,
    thumbnailUrl: `https://example.com/${i + 1}.jpg`,
    createTime: "2026-12-29T10:00:00Z",
  }));
}

beforeEach(() => {
  api.apiFetch.mockReset();
  api.apiFetch.mockImplementation(async (url: string) => {
    if (url === "/api/v1/channels?limit=100") {
      return {
        channels: [
          {
            id: "ch-1",
            platform: "google_reviews",
            listing_id: "loc-1",
            display_name: "Riyadh Branch",
            status: "active",
          },
          {
            id: "ch-2",
            platform: "google_reviews",
            listing_id: "loc-2",
            display_name: "Jeddah Branch",
            status: "active",
          },
        ],
      };
    }
    if (url === "/api/v1/locations/groups") return [];
    if (url.startsWith("/api/v1/channels/ch-1/google-media?")) {
      return { media: makeMedia(12) };
    }
    if (url.startsWith("/api/v1/channels/ch-2/google-media?")) {
      return { media: [] };
    }
    throw new Error(`unexpected apiFetch ${url}`);
  });
});

afterEach(() => {
  cleanup();
});

function renderGallery(props: { initialBranchId?: string } = {}) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false, gcTime: 0 } },
  });
  return render(
    <QueryClientProvider client={client}>
      <GoogleLiveGallery {...props} />
    </QueryClientProvider>,
  );
}

describe("GoogleLiveGallery", () => {
  it("opens on the selected branch and paginates its media", async () => {
    renderGallery({ initialBranchId: "loc-1" });

    expect(await screen.findByText("Showing 1–10 of 12")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Remove from Google" })).toHaveLength(10);
    expect(screen.getByText("Page 1 of 2")).toBeInTheDocument();
    // Only the selected branch's channel is queried, not all locations.
    expect(api.apiFetch).toHaveBeenCalledWith(
      "/api/v1/channels/ch-1/google-media?page_size=2500",
    );
    expect(api.apiFetch).not.toHaveBeenCalledWith(
      "/api/v1/channels/ch-2/google-media?page_size=2500",
    );

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByText("Showing 11–12 of 12")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Remove from Google" })).toHaveLength(2);

    fireEvent.change(screen.getByLabelText("Rows per page"), {
      target: { value: "20" },
    });
    expect(screen.getByText("Showing 1–12 of 12")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Remove from Google" })).toHaveLength(12);
    expect(screen.getByText("Page 1 of 1")).toBeInTheDocument();
  });
});
