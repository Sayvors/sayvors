import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import en from "@/lib/i18n/en";
import { apiFetch } from "@/lib/api-rag";
import FoodicsBranches from "./FoodicsBranches";

vi.mock("@/lib/api-rag", () => ({ apiFetch: vi.fn() }));
vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ t: en, locale: "en" }),
}));

const mockedFetch = vi.mocked(apiFetch);

const BRANCHES = {
  connected: true,
  status: "active",
  branches: [
    { id: "br-1", name: "Jubail Branch", reference: "B01", phone: null, channel_id: "ch-1" },
    { id: "br-2", name: "Dammam Branch", reference: null, phone: null, channel_id: null },
  ],
};

const CHANNELS = {
  channels: [
    { id: "ch-1", display_name: "Sayvors Jubail Branch", platform: "google_reviews", status: "active" },
    { id: "ch-2", display_name: "Sayvors Dammam Branch", platform: "google_reviews", status: "active" },
    { id: "ig-1", display_name: "Insta", platform: "instagram", status: "active" },
  ],
};

beforeEach(() => {
  mockedFetch.mockImplementation(async (url: unknown, options?: unknown) => {
    const path = String(url);
    if (path.includes("/integrations/foodics/branches/") && (options as { method?: string })?.method === "PUT") {
      const body = JSON.parse(String((options as { body?: string }).body));
      return { branch_id: "br-2", branch_name: "Dammam Branch", channel_id: body.channel_id };
    }
    if (path.includes("/integrations/foodics/branches")) return BRANCHES;
    if (path.includes("/channels?limit=100")) return CHANNELS;
    return {};
  });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("Foodics branch mapping", () => {
  it("lists branches with their mapping and only Google locations as choices", async () => {
    render(<FoodicsBranches />);

    expect(await screen.findByText("Jubail Branch")).toBeInTheDocument();
    expect(screen.getByText("Mapped")).toBeInTheDocument();
    // Also the option label inside the selects.
    expect(screen.getAllByText("Not mapped").length).toBeGreaterThan(0);

    const jubail = screen.getByLabelText("Jubail Branch location") as HTMLSelectElement;
    expect(jubail.value).toBe("ch-1");
    // Instagram is not a location and is never offered.
    expect(screen.queryByRole("option", { name: "Insta" })).not.toBeInTheDocument();
  });

  it("suggests a match by name but does not save it", async () => {
    render(<FoodicsBranches />);
    await screen.findByText("Dammam Branch");

    fireEvent.click(screen.getByRole("button", { name: "Suggest matches" }));

    const dammam = screen.getByLabelText("Dammam Branch location") as HTMLSelectElement;
    expect(dammam.value).toBe("ch-2");
    expect(screen.getByText("Suggested")).toBeInTheDocument();
    expect(mockedFetch).not.toHaveBeenCalledWith(
      expect.stringContaining("/branches/br-2"),
      expect.anything(),
    );
  });

  it("saving writes the chosen location", async () => {
    render(<FoodicsBranches />);
    await screen.findByText("Dammam Branch");

    fireEvent.change(screen.getByLabelText("Dammam Branch location"), {
      target: { value: "ch-2" },
    });
    fireEvent.click(screen.getAllByRole("button", { name: "Save" })[1]);

    await waitFor(() =>
      expect(mockedFetch).toHaveBeenCalledWith(
        "/api/v1/integrations/foodics/branches/br-2",
        expect.objectContaining({
          method: "PUT",
          body: JSON.stringify({ channel_id: "ch-2", branch_name: "Dammam Branch" }),
        }),
      ),
    );
    expect(await screen.findByRole("button", { name: "Saved" })).toBeDisabled();
  });

  it("says so when Foodics is not connected", async () => {
    mockedFetch.mockImplementation(async (url: unknown) => {
      const path = String(url);
      if (path.includes("/integrations/foodics/branches")) {
        return { connected: false, status: null, branches: [] };
      }
      if (path.includes("/channels?limit=100")) return { channels: [] };
      return {};
    });
    render(<FoodicsBranches />);

    expect(await screen.findByText(/Connect Foodics above/)).toBeInTheDocument();
  });
});
