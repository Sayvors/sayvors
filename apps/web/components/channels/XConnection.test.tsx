import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { xStatusQueryKey } from "@/lib/x-status";
import XConnection from "./XConnection";

vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: React.ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}));

function renderCard(accounts: object[] = []) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  client.setQueryData(xStatusQueryKey, { enabled: true, accounts });
  return render(
    <QueryClientProvider client={client}>
      <XConnection />
    </QueryClientProvider>,
  );
}

afterEach(() => {
  cleanup();
  vi.unstubAllEnvs();
});

describe("X connection card", () => {
  it("is hidden when the public flag is off", () => {
    vi.stubEnv("NEXT_PUBLIC_X_CONNECT_ENABLED", "false");

    renderCard();

    expect(screen.queryByText("X (Twitter)")).not.toBeInTheDocument();
  });

  it("offers connect when no account is linked", () => {
    vi.stubEnv("NEXT_PUBLIC_X_CONNECT_ENABLED", "true");

    renderCard();

    expect(screen.getByRole("link", { name: "Connect" })).toHaveAttribute(
      "href",
      "/dashboard/channels/x/connect",
    );
  });

  it("lists the connected account", () => {
    vi.stubEnv("NEXT_PUBLIC_X_CONNECT_ENABLED", "true");

    renderCard([
      {
        id: "c1",
        display_name: "Sayvors",
        avatar_url: null,
        status: "active",
        platform_user_id: "123",
      },
    ]);

    expect(screen.getByText("Sayvors")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open" })).toHaveAttribute(
      "href",
      "/dashboard/channels/x",
    );
  });
});
