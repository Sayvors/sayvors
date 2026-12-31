import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/lib/api-rag";
import McpConnections from "./McpConnections";

vi.mock("@/lib/api-rag", () => ({ apiFetch: vi.fn() }));
vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ locale: "en" }),
}));

const mockedFetch = vi.mocked(apiFetch);

const SCOPE_OPTIONS = {
  channels: [
    {
      id: "loc-malaz",
      name: "Malaz Branch",
      platform: "google_reviews",
      status: "active",
    },
    {
      id: "loc-olaya",
      name: "Olaya Branch",
      platform: "google_reviews",
      status: "active",
    },
  ],
};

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
    if (path === "/api/v1/mcp/scope-options") return SCOPE_OPTIONS as never;
    if (path.startsWith("/api/v1/mcp/usage")) {
      return {
        window_days: 30,
        summary: {
          calls: 0,
          ok: 0,
          denied: 0,
          errors: 0,
          avg_duration_ms: 0,
          last_call_at: null,
        },
        credentials: [],
        by_tool: [],
        recent_errors: [],
      } as never;
    }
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

describe("MCP Auto Pilot features", () => {
  it("shows per-connection usage summary and top tools", async () => {
    mockedFetch.mockImplementation(async (path) => {
      if (path === "/api/v1/mcp/tokens") return [] as never;
      if (path === "/api/v1/mcp/oauth/connections") return [] as never;
      if (path === "/api/v1/mcp/scope-options") return SCOPE_OPTIONS as never;
      if (path === "/api/v1/mcp/settings") {
        return { auto_approve_actions: false, auto_approve_features: [] } as never;
      }
      if (path.startsWith("/api/v1/mcp/usage")) {
        return {
          window_days: 30,
          summary: {
            calls: 12,
            ok: 10,
            denied: 1,
            errors: 1,
            avg_duration_ms: 42,
            last_call_at: "2026-12-20T10:00:00Z",
          },
          credentials: [
            {
              kind: "pat",
              credential_id: "tok-1",
              label: "Muse",
              prefix: "svm_abc",
              scopes: ["sayvors:read"],
              status: "active",
              created_at: null,
              last_used_at: "2026-12-20T10:00:00Z",
              calls: 12,
              ok: 10,
              denied: 1,
              errors: 1,
              avg_duration_ms: 42,
              last_call_at: "2026-12-20T10:00:00Z",
            },
          ],
          by_tool: [
            {
              tool_name: "sayvors_guard_status",
              calls: 8,
              ok: 7,
              failed: 1,
              avg_duration_ms: 35,
            },
          ],
          recent_errors: [],
        } as never;
      }
      throw new Error(`unexpected apiFetch ${path}`);
    });
    render(<McpConnections />);
    expect(await screen.findAllByText("12")).toHaveLength(2);
    expect(screen.getByText("Muse")).toBeInTheDocument();
    expect(screen.getByText("sayvors_guard_status")).toBeInTheDocument();
    expect(screen.getByText("MCP usage")).toBeInTheDocument();
  });

  it("toggles per-feature Auto Pilot with turn on all and turn off all", async () => {
    let saved = {
      auto_approve_actions: false,
      auto_approve_features: [] as string[],
    };
    mockedFetch.mockImplementation(async (path, init) => {
      if (path === "/api/v1/mcp/tokens") return [] as never;
      if (path === "/api/v1/mcp/oauth/connections") return [] as never;
      if (path === "/api/v1/mcp/scope-options") return SCOPE_OPTIONS as never;
      if (path.startsWith("/api/v1/mcp/usage")) {
        return {
          window_days: 30,
          summary: {
            calls: 0,
            ok: 0,
            denied: 0,
            errors: 0,
            avg_duration_ms: 0,
            last_call_at: null,
          },
          credentials: [],
          by_tool: [],
          recent_errors: [],
        } as never;
      }
      if (path === "/api/v1/mcp/settings" && init?.method === "PUT") {
        const body = JSON.parse(String(init?.body ?? "{}"));
        saved = {
          auto_approve_actions: Boolean(body.auto_approve_actions),
          auto_approve_features: Array.isArray(body.auto_approve_features)
            ? body.auto_approve_features
            : [],
        };
        return saved as never;
      }
      if (path === "/api/v1/mcp/settings") return saved as never;
      throw new Error(`unexpected apiFetch ${path}`);
    });

    render(<McpConnections />);
    expect(
      await screen.findByText("Workspace MCP Auto Pilot"),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Configure" }));
    const reviews = await screen.findByRole("checkbox", {
      name: /^Review replies/,
    });
    const reports = screen.getByRole("checkbox", { name: /^Reports/ });
    expect(reviews).not.toBeChecked();
    expect(screen.getByText(/Auto Pilot is OFF/)).toBeInTheDocument();

    fireEvent.click(reviews);
    await waitFor(() =>
      expect(saved).toEqual({
        auto_approve_actions: false,
        auto_approve_features: ["review_replies"],
      }),
    );
    expect(
      await screen.findByText(/Auto Pilot is PARTIAL — 1 of 10/),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Turn on all" }));
    await waitFor(() =>
      expect(saved.auto_approve_actions).toBe(true),
    );
    expect(saved.auto_approve_features).toHaveLength(10);
    expect(await screen.findByText(/Auto Pilot is ON/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Turn off all" }));
    await waitFor(() => expect(saved.auto_approve_features).toEqual([]));
    expect(saved.auto_approve_actions).toBe(false);
    expect(
      await screen.findByText(/Auto Pilot is OFF/),
    ).toBeInTheDocument();
    expect(reports).not.toBeChecked();
  });
});

describe("MCP connections create form", () => {
  it("shows a plan-inactive banner and disables creation while lapsed", async () => {
    mockedFetch.mockImplementation(async (path) => {
      if (path === "/api/v1/mcp/access") {
        return {
          active: false,
          reason: "trial_ended",
          message: "The free trial ended.",
        } as never;
      }
      if (path === "/api/v1/mcp/tokens") return [] as never;
      if (path === "/api/v1/mcp/oauth/connections") return [] as never;
      if (path === "/api/v1/mcp/scope-options") return SCOPE_OPTIONS as never;
      if (path === "/api/v1/mcp/settings") {
        return { auto_approve_actions: false, auto_approve_features: [] } as never;
      }
      if (path.startsWith("/api/v1/mcp/usage")) {
        return {
          window_days: 30,
          summary: {
            calls: 0,
            ok: 0,
            denied: 0,
            errors: 0,
            avg_duration_ms: 0,
            last_call_at: null,
          },
          credentials: [],
          by_tool: [],
          recent_errors: [],
        } as never;
      }
      throw new Error(`unexpected apiFetch ${path}`);
    });

    render(<McpConnections />);
    expect(
      await screen.findByText("MCP is paused while your plan is inactive"),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/The free trial for this workspace has ended/),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "View plans" })).toHaveAttribute(
      "href",
      "/dashboard/plans",
    );
    expect(
      screen.getByRole("button", { name: /New connection/ }),
    ).toBeDisabled();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  async function openCreateDialog() {
    fireEvent.click(
      await screen.findByRole("button", { name: /New connection/ }),
    );
    return screen.findByRole("dialog", { name: "Create connection" });
  }

  it("autopilot grants every scope and turns on Auto Pilot with one click", async () => {
    render(<McpConnections />);
    await openCreateDialog();
    expect(
      screen.getByText("Permissions for this new connection"),
    ).toBeInTheDocument();
    const nameInput = await screen.findByPlaceholderText("e.g. ChatGPT");
    fireEvent.change(nameInput, { target: { value: "Muse" } });

    const autoPilot = screen.getByRole("checkbox", {
      name: /Grant all permissions \+ turn on Auto Pilot/,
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

  it("creates a branch-scoped token when a location is selected", async () => {
    render(<McpConnections />);
    await openCreateDialog();
    const nameInput = await screen.findByPlaceholderText("e.g. ChatGPT");
    fireEvent.change(nameInput, { target: { value: "Malaz Muse" } });
    const branch = await screen.findByRole("checkbox", {
      name: /Malaz Branch/,
    });
    fireEvent.click(branch);
    expect(screen.getByText("1 selected")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Create connection" }));

    await waitFor(() => {
      const post = mockedFetch.mock.calls.find(
        ([path, init]) =>
          path === "/api/v1/mcp/tokens" && init?.method === "POST",
      );
      expect(post).toBeTruthy();
      expect(JSON.parse(String(post?.[1]?.body))).toEqual({
        name: "Malaz Muse",
        channel_scope: ["loc-malaz"],
      });
    });
  });

  it("unchecking autopilot restores the manual scope selection", async () => {
    render(<McpConnections />);
    await openCreateDialog();
    const nameInput = await screen.findByPlaceholderText("e.g. ChatGPT");
    fireEvent.change(nameInput, { target: { value: "Claude" } });

    fireEvent.click(
      screen.getByRole("checkbox", { name: /Allow preparing drafts/ }),
    );
    const autoPilot = screen.getByRole("checkbox", {
      name: /Grant all permissions \+ turn on Auto Pilot/,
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
