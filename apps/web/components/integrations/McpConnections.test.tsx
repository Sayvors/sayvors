import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/lib/api-rag";
import McpConnections from "./McpConnections";

vi.mock("@/lib/api-rag", () => ({ apiFetch: vi.fn() }));
vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ locale: "en" }),
}));

const mockedFetch = vi.mocked(apiFetch);

const CREATED = {
  id: "tok-1",
  name: "Muse",
  prefix: "svm_abc",
  scopes: [
    "sayvors:read",
    "sayvors:draft",
    "sayvors:write",
    "sayvors:publish",
  ],
  created_at: "2026-12-19T10:00:00Z",
  last_used_at: null,
  revoked_at: null,
  token: "svm_secret_value",
  mcp_url: "https://api.sayvors.com/api/v1/mcp",
  auto_pilot: true,
};

beforeEach(() => {
  mockedFetch.mockImplementation(async (path, init) => {
    if (path === "/api/v1/mcp/tokens" && init?.method === "POST") {
      return CREATED as never;
    }
    if (path === "/api/v1/mcp/tokens") return [] as never;
    if (path === "/api/v1/mcp/oauth/connections") return [] as never;
    if (path === "/api/v1/mcp/settings") {
      return { auto_approve_actions: false } as never;
    }
    throw new Error(`unexpected apiFetch ${path}`);
  });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("MCP connections create form", () => {
  it("autopilot grants every scope and turns on Auto Pilot with one click", async () => {
    render(<McpConnections />);
    const nameInput = await screen.findByPlaceholderText("e.g. ChatGPT");
    fireEvent.change(nameInput, { target: { value: "Muse" } });

    const autoPilot = screen.getByRole("checkbox", {
      name: /Autopilot — allow everything/,
    });
    fireEvent.click(autoPilot);

    for (const label of [
      "Allow preparing drafts",
      "Allow ticket actions",
      "Allow publish requests",
    ]) {
      const box = screen.getByRole("checkbox", { name: new RegExp(label) });
      expect(box).toBeChecked();
      expect(box).toBeDisabled();
    }

    fireEvent.click(screen.getByRole("button", { name: "Create connection" }));

    await waitFor(() => {
      const post = mockedFetch.mock.calls.find(
        ([path, init]) =>
          path === "/api/v1/mcp/tokens" && init?.method === "POST",
      );
      expect(post).toBeTruthy();
      expect(JSON.parse(String(post?.[1]?.body))).toEqual({
        name: "Muse",
        scopes: [
          "sayvors:read",
          "sayvors:draft",
          "sayvors:write",
          "sayvors:publish",
        ],
        auto_pilot: true,
      });
    });

    expect(
      await screen.findByText(/Auto Pilot is ON/),
    ).toBeInTheDocument();
  });

  it("unchecking autopilot restores the manual scope selection", async () => {
    render(<McpConnections />);
    const nameInput = await screen.findByPlaceholderText("e.g. ChatGPT");
    fireEvent.change(nameInput, { target: { value: "Claude" } });

    fireEvent.click(
      screen.getByRole("checkbox", { name: /Allow preparing drafts/ }),
    );
    const autoPilot = screen.getByRole("checkbox", {
      name: /Autopilot — allow everything/,
    });
    fireEvent.click(autoPilot);
    fireEvent.click(autoPilot);

    expect(
      screen.getByRole("checkbox", { name: /Allow preparing drafts/ }),
    ).toBeChecked();
    expect(
      screen.getByRole("checkbox", { name: /Allow ticket actions/ }),
    ).not.toBeChecked();
    expect(
      screen.getByRole("checkbox", { name: /Allow publish requests/ }),
    ).not.toBeChecked();

    fireEvent.click(screen.getByRole("button", { name: "Create connection" }));

    await waitFor(() => {
      const post = mockedFetch.mock.calls.find(
        ([path, init]) =>
          path === "/api/v1/mcp/tokens" && init?.method === "POST",
      );
      expect(post).toBeTruthy();
      expect(JSON.parse(String(post?.[1]?.body))).toEqual({
        name: "Claude",
        scopes: ["sayvors:read", "sayvors:draft"],
      });
    });
  });
});
