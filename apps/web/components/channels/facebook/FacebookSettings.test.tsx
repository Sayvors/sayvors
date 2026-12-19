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
    const method = (options as { method?: string } | undefined)?.method;
    if (path.includes("/automation") && method === "PUT") {
      const patch = JSON.parse(String((options as { body?: string }).body));
      return {
        enabled: true, auto_reply: true, auto_hide: true, dry_run: false,
        min_confidence: 0.75, daily_action_cap: 20, hourly_action_cap: 5, ...patch,
      };
    }
    if (path.includes("/automation")) {
      return {
        enabled: true, auto_reply: true, auto_hide: true, dry_run: false,
        min_confidence: 0.75, daily_action_cap: 20, hourly_action_cap: 5,
      };
    }
    if (path.includes("/autoreply") && method === "PUT") {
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

  it("comment Autopilot switches are real and save", async () => {
    const open = vi.fn();
    render(
      <FacebookSettings
        pageId="page-1"
        pageName="P"
        channelId="ch-1"
        onOpenComments={open}
      />,
    );

    const autopilot = await screen.findByRole("switch", { name: "Comment Autopilot" });
    await waitFor(() => expect(autopilot).toBeChecked());

    fireEvent.click(screen.getByRole("switch", { name: "Hide spam and abuse" }));

    await waitFor(() =>
      expect(mockedFetch).toHaveBeenCalledWith(
        "/api/v1/meta/facebook/page-1/automation",
        expect.objectContaining({
          method: "PUT",
          body: JSON.stringify({ auto_hide: false }),
        }),
      ),
    );

    fireEvent.click(screen.getByRole("button", { name: /Open Comments/ }));
    expect(open).toHaveBeenCalled();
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
