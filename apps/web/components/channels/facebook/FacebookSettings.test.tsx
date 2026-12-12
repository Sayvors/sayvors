import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/lib/api-rag";
import FacebookSettings from "./FacebookSettings";

vi.mock("@/lib/api-rag", () => ({ apiFetch: vi.fn() }));
vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ locale: "en" }),
}));

const mockedFetch = vi.mocked(apiFetch);

beforeEach(() => {
  mockedFetch.mockImplementation(async (url: unknown, options?: unknown) => {
    const path = String(url);
    if (path.includes("/autoreply") && (options as { method?: string })?.method === "PUT") {
      return { enabled: false };
    }
    if (path.includes("/autoreply")) return { enabled: true };
    return {};
  });
});

afterEach(() => {
  cleanup();
  mockedFetch.mockReset();
});

describe("Facebook settings", () => {
  it("shows the Page facts and the real DM switch", async () => {
    render(
      <FacebookSettings
        pageId="page-1"
        pageName="Anmol.Balbala"
        channelId="ch-1"
        onOpenComments={() => {}}
      />,
    );

    expect(screen.getByText("Anmol.Balbala")).toBeInTheDocument();
    expect(screen.getByText("page-1")).toBeInTheDocument();
    const dm = await screen.findByRole("switch", { name: "AI answers DMs" });
    await waitFor(() => expect(dm).toBeChecked());
  });

  it("saving the DM switch writes the channel config", async () => {
    render(
      <FacebookSettings
        pageId="page-1"
        pageName="P"
        channelId="ch-1"
        onOpenComments={() => {}}
      />,
    );

    const dm = await screen.findByRole("switch", { name: "AI answers DMs" });
    await waitFor(() => expect(dm).toBeChecked());
    fireEvent.click(dm);

    await waitFor(() =>
      expect(mockedFetch).toHaveBeenCalledWith(
        "/api/v1/channels/ch-1/autoreply",
        expect.objectContaining({
          method: "PUT",
          body: JSON.stringify({ enabled: false }),
        }),
      ),
    );
    expect(await screen.findByText("Saved.")).toBeInTheDocument();
  });

  it("the comments card jumps to the comments tab (no fake toggle)", () => {
    const open = vi.fn();
    render(
      <FacebookSettings
        pageId="page-1"
        pageName="P"
        channelId="ch-1"
        onOpenComments={open}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: /Open Comments/ }));

    expect(open).toHaveBeenCalled();
    expect(
      screen.queryByRole("switch", { name: /comment/i }),
    ).not.toBeInTheDocument();
  });

  it("without a channel it says so instead of showing a dead switch", () => {
    render(
      <FacebookSettings
        pageId="page-1"
        pageName="P"
        channelId={null}
        onOpenComments={() => {}}
      />,
    );

    expect(
      screen.getByText(/No Facebook channel found for this Page yet/),
    ).toBeInTheDocument();
    expect(screen.queryByRole("switch", { name: "AI answers DMs" })).not.toBeInTheDocument();
  });
});
