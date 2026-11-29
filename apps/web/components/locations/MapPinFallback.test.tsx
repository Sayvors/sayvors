import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("@/lib/api-rag", () => ({ apiFetch: vi.fn() }));

import { apiFetch } from "@/lib/api-rag";
import MapPinFallback from "./MapPinFallback";

const mockFetch = vi.mocked(apiFetch);

describe("MapPinFallback", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("resolves coordinates and reports the pin", async () => {
    mockFetch.mockResolvedValue({ latitude: 24.73109, longitude: 46.711342 });
    const onChange = vi.fn();
    const user = userEvent.setup();
    render(<MapPinFallback value={null} onChange={onChange} />);

    await user.type(
      screen.getByLabelText("Google Maps link or coordinates"),
      "24.73109, 46.711342",
    );
    await user.click(screen.getByRole("button", { name: "Use pin" }));

    expect(mockFetch).toHaveBeenCalledWith(
      "/api/v1/locations/map-pin",
      expect.objectContaining({ method: "POST" }),
    );
    expect(onChange).toHaveBeenCalledWith({ lat: 24.73109, lng: 46.711342 });
  });

  it("shows a safe error when the link cannot be resolved", async () => {
    mockFetch.mockRejectedValue(
      new Error("That Google Maps link could not be resolved."),
    );
    const user = userEvent.setup();
    render(<MapPinFallback value={null} onChange={vi.fn()} />);

    await user.type(
      screen.getByLabelText("Google Maps link or coordinates"),
      "https://maps.app.goo.gl/broken",
    );
    await user.click(screen.getByRole("button", { name: "Use pin" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "could not be resolved",
    );
  });

  it("clears an existing pin", async () => {
    const onChange = vi.fn();
    const user = userEvent.setup();
    render(
      <MapPinFallback
        value={{ lat: 24.73109, lng: 46.711342 }}
        onChange={onChange}
      />,
    );

    expect(screen.getByText("Pin set: 24.731090, 46.711342")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Clear pin" }));

    expect(onChange).toHaveBeenCalledWith(null);
  });
});
