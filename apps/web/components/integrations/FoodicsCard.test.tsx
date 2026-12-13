import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import en from "@/lib/i18n/en";
import { apiFetch } from "@/lib/api-rag";
import FoodicsCard from "./FoodicsCard";

vi.mock("@/lib/api-rag", () => ({ apiFetch: vi.fn() }));
vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ t: en, locale: "en" }),
}));

const mockedFetch = vi.mocked(apiFetch);

const CONNECTION = {
  id: "conn-1",
  provider: "foodics",
  business_id: "biz-1",
  business_name: "MenteE",
  status: "active",
  connected_at: "2026-12-13T10:00:00Z",
  last_sync_at: null,
  last_error: null,
};

beforeEach(() => {
  process.env.NEXT_PUBLIC_FOODICS_CONNECT_ENABLED = "true";
  mockedFetch.mockResolvedValue([CONNECTION] as never);
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  delete process.env.NEXT_PUBLIC_FOODICS_CONNECT_ENABLED;
});

describe("Foodics integration card", () => {
  it("shows the connected business and its status", async () => {
    render(<FoodicsCard />);

    expect(await screen.findByText("MenteE")).toBeInTheDocument();
    expect(screen.getByText(/Connected/)).toBeInTheDocument();
  });

  it("disconnect is a two-step action", async () => {
    render(<FoodicsCard />);
    await screen.findByText("MenteE");

    fireEvent.click(screen.getByRole("button", { name: "Disconnect" }));
    expect(mockedFetch).not.toHaveBeenCalledWith(
      expect.stringContaining("/integrations/foodics/conn-1"),
      expect.anything(),
    );

    fireEvent.click(screen.getByRole("button", { name: "Really disconnect?" }));
    await waitFor(() =>
      expect(mockedFetch).toHaveBeenCalledWith(
        "/api/v1/integrations/foodics/conn-1",
        expect.objectContaining({ method: "DELETE" }),
      ),
    );
  });

  it("when nothing is connected it offers connect, unless the flag is off", async () => {
    mockedFetch.mockResolvedValue([] as never);
    render(<FoodicsCard />);

    expect(await screen.findByRole("button", { name: "Connect Foodics" })).toBeEnabled();
    cleanup();

    process.env.NEXT_PUBLIC_FOODICS_CONNECT_ENABLED = "false";
    render(<FoodicsCard />);

    const button = await screen.findByRole("button", { name: "Connect Foodics" });
    expect(button).toBeDisabled();
    expect(screen.getByText(/paused on this deployment/)).toBeInTheDocument();
  });
});
