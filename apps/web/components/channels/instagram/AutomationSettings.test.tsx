import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/lib/api-rag";
import AutomationSettings from "./AutomationSettings";

vi.mock("@/lib/api-rag", () => ({ apiFetch: vi.fn() }));
vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ locale: "en" }),
}));

const mockedFetch = vi.mocked(apiFetch);

const AUTOMATION = {
  channel_id: "ig-ch",
  enabled: true,
  auto_reply: true,
  auto_hide: true,
  dry_run: false,
  min_confidence: 0.75,
  daily_action_cap: 20,
  hourly_action_cap: 5,
  use_post_context: true,
  use_thread_context: true,
  use_prefilter: true,
};

function renderSettings() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <AutomationSettings channelId="ig-ch" igId="178" />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  mockedFetch.mockImplementation(async (url: unknown, options?: unknown) => {
    const path = String(url);
    const method = (options as { method?: string } | undefined)?.method;
    if (path.includes("/automation") && method === "PUT") {
      const patch = JSON.parse(String((options as { body?: string }).body));
      return { ...AUTOMATION, ...patch };
    }
    if (path.includes("/automation")) return AUTOMATION;
    if (path.includes("/autoreply") && method === "PUT") return { enabled: false };
    if (path.includes("/autoreply")) return { enabled: true };
    return {};
  });
});

afterEach(() => {
  cleanup();
  mockedFetch.mockReset();
});

describe("Instagram automation settings", () => {
  it("shows both loops with their current state", async () => {
    renderSettings();

    expect(await screen.findByRole("switch", { name: "AI answers DMs" })).toBeChecked();
    expect(await screen.findByRole("switch", { name: "Comment Autopilot" })).toBeChecked();
    expect(screen.getByRole("switch", { name: "Hide spam and abuse" })).toBeChecked();
    expect(screen.getByRole("switch", { name: "Dry run" })).not.toBeChecked();
    // Numbers are editable and reflect the stored values.
    expect(screen.getByLabelText("Minimum confidence")).toHaveValue("0.75");
    expect(screen.getByLabelText("Daily action cap")).toHaveValue("20");
    expect(screen.getByLabelText("Hourly action cap")).toHaveValue("5");
  });

  it("saving a switch writes it immediately", async () => {
    renderSettings();

    const reply = await screen.findByRole("switch", { name: "Reply to comments" });
    fireEvent.click(reply);

    await waitFor(() =>
      expect(mockedFetch).toHaveBeenCalledWith(
        "/api/v1/meta/instagram/178/automation",
        expect.objectContaining({
          method: "PUT",
          body: JSON.stringify({ auto_reply: false }),
        }),
      ),
    );
    expect(await screen.findByText("Saved.")).toBeInTheDocument();
  });

  it("the DM switch hits the channel auto-reply endpoint", async () => {
    renderSettings();

    const dm = await screen.findByRole("switch", { name: "AI answers DMs" });
    fireEvent.click(dm);

    await waitFor(() =>
      expect(mockedFetch).toHaveBeenCalledWith(
        "/api/v1/channels/ig-ch/autoreply",
        expect.objectContaining({
          method: "PUT",
          body: JSON.stringify({ enabled: false }),
        }),
      ),
    );
  });

  it("sub-switches are disabled while Autopilot is off", async () => {
    mockedFetch.mockImplementation(async (url: unknown) => {
      const path = String(url);
      if (path.includes("/automation")) return { ...AUTOMATION, enabled: false };
      if (path.includes("/autoreply")) return { enabled: true };
      return {};
    });

    renderSettings();

    expect(await screen.findByRole("switch", { name: "Reply to comments" })).toBeDisabled();
  });
});
