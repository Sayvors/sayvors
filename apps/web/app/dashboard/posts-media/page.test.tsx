import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const state = vi.hoisted(() => ({
  search: "",
  pathname: "/dashboard/posts-media",
  replace: vi.fn(),
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: state.replace }),
  usePathname: () => state.pathname,
  useSearchParams: () => new URLSearchParams(state.search),
}));
vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({
    t: { ia: { menuProducts: "Menu & products" } },
    locale: "en",
  }),
}));
vi.mock("@/components/dashboard/PublishedPosts", () => ({ default: () => <div data-testid="published-posts" /> }));
vi.mock("@/components/dashboard/publish/PublishComposer", () => ({ default: () => <div data-testid="publish-composer" /> }));
vi.mock("@/components/dashboard/GoogleLiveGallery", () => ({ default: () => <div data-testid="google-live-gallery" /> }));
vi.mock("@/components/dashboard/RecommendationsPanel", () => ({ default: () => <div data-testid="recommendations-panel" /> }));
vi.mock("@/components/integrations/FoodicsMenu", () => ({ default: () => <div data-testid="foodics-menu" /> }));
vi.mock("@/components/integrations/FoodicsProducts", () => ({ default: () => <div data-testid="foodics-products" /> }));
vi.mock("@/lib/api-rag", () => ({ apiFetch: vi.fn() }));
vi.mock("@/components/LogoLoader", () => ({ default: () => <div data-testid="logo-loader" /> }));

import PostsMediaPage from "./page";

beforeEach(() => {
  state.search = "";
  state.pathname = "/dashboard/posts-media";
  state.replace.mockReset();
});

afterEach(() => {
  cleanup();
});

describe("Posts & media IA", () => {
  it("defaults to posts feed", async () => {
    render(<PostsMediaPage />);
    expect(await screen.findByTestId("published-posts")).toBeInTheDocument();
  });

  it("shows Foodics menu and products when view=foodics", async () => {
    state.search = "view=foodics";
    render(<PostsMediaPage />);
    expect(await screen.findByTestId("foodics-products")).toBeInTheDocument();
    expect(screen.getByTestId("foodics-menu")).toBeInTheDocument();
    expect(screen.queryByTestId("published-posts")).not.toBeInTheDocument();
  });

  it("accepts legacy tab=foodics and opens Google live view", async () => {
    state.search = "tab=foodics";
    const first = render(<PostsMediaPage />);
    expect(await screen.findByTestId("foodics-products")).toBeInTheDocument();
    first.unmount();

    state.search = "tab=google";
    render(<PostsMediaPage />);
    expect(await screen.findByTestId("google-live-gallery")).toBeInTheDocument();
  });
});
