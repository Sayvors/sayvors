import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ComponentProps } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import ar from "@/lib/i18n/ar";
import en from "@/lib/i18n/en";
import type { WorkspaceContext } from "@/lib/permissions";

const state = vi.hoisted(() => ({
  pathname: "/dashboard",
  team: undefined as WorkspaceContext | undefined,
  locale: "en" as "en" | "ar",
  toggleChat: vi.fn(),
  toggleTheme: vi.fn(),
  logout: vi.fn(),
  setLocale: vi.fn(),
}));

const nav = vi.hoisted(() => ({
  apiFetch: vi.fn(),
  fetchPilotChannels: vi.fn(),
}));

vi.mock("next/navigation", () => ({ usePathname: () => state.pathname }));
vi.mock("next/link", () => ({
  default: ({ href, children, ...props }: ComponentProps<"a">) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));
vi.mock("@/components/ThemeProvider", () => ({
  useTheme: () => ({ theme: "light", toggle: state.toggleTheme }),
}));
vi.mock("@/lib/i18n/I18nProvider", async () => {
  const enMod = await vi.importActual<typeof import("@/lib/i18n/en")>("@/lib/i18n/en");
  const arMod = await vi.importActual<typeof import("@/lib/i18n/ar")>("@/lib/i18n/ar");
  return {
    useI18n: () => ({
      locale: state.locale,
      t: state.locale === "ar" ? arMod.default : enMod.default,
      setLocale: state.setLocale,
    }),
  };
});
vi.mock("@/lib/auth-context", () => ({
  useAuth: () => ({
    user: {
      first_name: "Nora",
      last_name: "Ali",
      email: "nora@example.com",
      avatar_url: null,
    },
    logout: state.logout,
  }),
}));
vi.mock("@/lib/chat-store", () => ({
  toggleChat: state.toggleChat,
  useChatOpen: () => false,
}));
vi.mock("@/lib/use-team-context", () => ({
  useTeamContext: () => ({ data: state.team }),
}));
vi.mock("@/lib/api-rag", () => ({ apiFetch: nav.apiFetch }));
vi.mock("@/lib/api-autopilot", () => ({
  derivePilotState: () => "none",
  fetchPilotChannels: nav.fetchPilotChannels,
  setPilot: vi.fn(),
}));
vi.mock("@/components/dashboard/AutoPilotDialog", () => ({ default: () => null }));
vi.mock("@/components/dashboard/NotificationsBell", () => ({
  default: () => <div data-testid="notifications-bell" />,
}));
vi.mock("@/components/dashboard/SearchPalette", () => ({
  default: ({ onClose }: { onClose: () => void }) => (
    <div role="dialog" aria-label="search-palette" data-testid="search-palette">
      <button type="button" onClick={onClose}>
        close-search
      </button>
    </div>
  ),
}));
vi.mock("@/components/dashboard/UserAvatar", () => ({
  default: ({ initials }: { initials: string }) => <span data-testid="avatar">{initials}</span>,
}));

import Header from "./Header";

async function openAccountMenu() {
  fireEvent.click(screen.getByRole("button", { name: en.account.menu }));
  return screen.getByRole("link", { name: /Nora Ali/ });
}

beforeEach(() => {
  vi.clearAllMocks();
  state.pathname = "/dashboard";
  state.team = { is_owner: true, permissions: [], channel_overrides: {} };
  state.locale = "en";
  nav.apiFetch.mockResolvedValue({ pending: 2 });
  nav.fetchPilotChannels.mockResolvedValue([]);
});

afterEach(() => {
  cleanup();
});

describe("Header workspace menu and IA links", () => {
  it("shows identity profile, Team and Settings to an owner with canonical destinations", async () => {
    render(<Header />);
    await waitFor(() =>
      expect(screen.getByRole("link", { name: /Approvals/ })).toHaveAttribute(
        "href",
        "/dashboard/customers?tab=inbox&view=approvals&approval=needs-approval",
      ),
    );

    const identity = await openAccountMenu();
    expect(identity).toHaveAttribute("href", "/dashboard/settings?tab=accountTeam&view=profile");
    expect(screen.getByRole("link", { name: en.header.team })).toHaveAttribute(
      "href",
      "/dashboard/team",
    );
    expect(screen.getByRole("link", { name: en.account.settings })).toHaveAttribute(
      "href",
      "/dashboard/settings",
    );
    // One Help entry lives in the sidebar; the header only keeps Ask Sayvors.
    expect(screen.queryByRole("link", { name: en.account.help })).not.toBeInTheDocument();
    expect(screen.queryByTestId("search-palette")).not.toBeInTheDocument();
  });

  it("hides Team and Settings rows from Staff", async () => {
    state.team = {
      is_owner: false,
      permissions: ["reviews.view"],
      role_name: "Agent",
      channel_overrides: {},
    };
    render(<Header />);
    await openAccountMenu();

    expect(screen.getByRole("link", { name: /Nora Ali/ })).toHaveAttribute(
      "href",
      "/dashboard/settings?tab=accountTeam&view=profile",
    );
    expect(screen.queryByRole("link", { name: en.header.team })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: en.account.settings })).not.toBeInTheDocument();
  });

  it("shows Team but not Settings to a member with team.view", async () => {
    state.team = {
      is_owner: false,
      permissions: ["team.view"],
      role_name: "Agent",
      channel_overrides: {},
    };
    render(<Header />);
    await openAccountMenu();
    expect(screen.getByRole("link", { name: en.header.team })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: en.account.settings })).not.toBeInTheDocument();
  });

  it("treats team.manage / Admin roles as owner tier for Settings", async () => {
    state.team = {
      is_owner: false,
      permissions: ["team.manage"],
      role_name: "Operations",
      channel_overrides: {},
    };
    const { unmount } = render(<Header />);
    await openAccountMenu();
    expect(screen.getByRole("link", { name: en.header.team })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: en.account.settings })).toBeInTheDocument();
    unmount();

    state.team = {
      is_owner: false,
      permissions: [],
      role_name: "Admin",
      channel_overrides: {},
    };
    render(<Header />);
    await openAccountMenu();
    expect(screen.getByRole("link", { name: en.account.settings })).toBeInTheDocument();
  });

  it("fails open while the role context is still unknown", async () => {
    state.team = undefined;
    render(<Header />);
    await openAccountMenu();
    expect(screen.getByRole("link", { name: en.account.settings })).toBeInTheDocument();
  });
});

describe("Header global entry points", () => {
  it("keeps a single Ask Sayvors button, search shortcut, and localized mobile menu", async () => {
    render(<Header />);
    const askButtons = screen.getAllByRole("button", { name: en.header.ask });
    expect(askButtons).toHaveLength(1);
    fireEvent.click(askButtons[0]);
    expect(state.toggleChat).toHaveBeenCalledTimes(1);

    expect(screen.queryByTestId("search-palette")).not.toBeInTheDocument();
    fireEvent.keyDown(document, { key: "k", ctrlKey: true });
    expect(screen.getByTestId("search-palette")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "close-search" }));
    expect(screen.queryByTestId("search-palette")).not.toBeInTheDocument();

    const listener = vi.fn();
    window.addEventListener("open-nav-drawer", listener);
    fireEvent.click(screen.getByRole("button", { name: en.nav.openMenu }));
    expect(listener).toHaveBeenCalledTimes(1);
    window.removeEventListener("open-nav-drawer", listener);
  });

  it("shows the section crumb for legacy/old paths and Arabic labels in RTL", async () => {
    state.pathname = "/dashboard/guard";
    const { rerender } = render(<Header />);
    const crumb = screen.getByRole("navigation", { name: "Breadcrumb" });
    expect(within(crumb).getByText(en.ia.sections.protection)).toBeInTheDocument();

    state.locale = "ar";
    state.pathname = "/dashboard/settings";
    rerender(<Header />);
    const arCrumb = screen.getByRole("navigation", { name: "Breadcrumb" });
    expect(within(arCrumb).getByText(ar.ia.sections.settings)).toBeInTheDocument();
  });

  it("shows pending approval count and opens the profile menu only once", async () => {
    render(<Header />);
    await waitFor(() =>
      expect(screen.getByRole("link", { name: /2 pending approval/ })).toBeInTheDocument(),
    );
    const menuButton = screen.getByRole("button", { name: en.account.menu });
    expect(menuButton).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(menuButton);
    expect(menuButton).toHaveAttribute("aria-expanded", "true");
    // The menu contains exactly one identity link; no duplicated "My profile" row.
    expect(screen.getAllByRole("link", { name: /Nora Ali/ })).toHaveLength(1);
  });
});
