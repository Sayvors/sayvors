import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import en from "@/lib/i18n/en";
import { apiFetch } from "@/lib/api-rag";
import FoodicsChannelCard from "./FoodicsChannelCard";

vi.mock("@/lib/api-rag", () => ({ apiFetch: vi.fn() }));
vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ t: en, locale: "en" }),
}));
vi.mock("next/link", () => ({
  default: ({ href, children, className }: { href: string; children: React.ReactNode; className?: string }) => (
    <a href={href} className={className}>{children}</a>
  ),
}));

const mockedFetch = vi.mocked(apiFetch);

beforeEach(() => {
  process.env.NEXT_PUBLIC_FOODICS_CONNECT_ENABLED = "true";
  mockedFetch.mockResolvedValue([] as never);
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("Foodics row on Channels", () => {
  it("links to the Foodics hub and shows the connected business", async () => {
    mockedFetch.mockResolvedValue([
      { id: "c1", business_name: "MenteE", status: "active" },
    ] as never);
    render(<FoodicsChannelCard />);

    expect(await screen.findByText("MenteE")).toBeInTheDocument();
    expect(screen.getByText("Connected")).toBeInTheDocument();
    expect(screen.getByRole("link")).toHaveAttribute("href", "/dashboard/settings?tab=connections&channel=foodics&view=settings");
  });

  it("shows not connected when there is no connection", async () => {
    render(<FoodicsChannelCard />);

    expect(await screen.findByText("Not connected")).toBeInTheDocument();
  });

  it("is hidden unless the Foodics pilot flag is enabled", () => {
    delete process.env.NEXT_PUBLIC_FOODICS_CONNECT_ENABLED;
    const { container } = render(<FoodicsChannelCard />);
    expect(container).toBeEmptyDOMElement();
  });
});
