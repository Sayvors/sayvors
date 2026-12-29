import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import ar from "@/lib/i18n/ar";
import en from "@/lib/i18n/en";
import type { WorkspaceContext } from "@/lib/permissions";

const state = vi.hoisted(() => ({
  team: undefined as WorkspaceContext | undefined,
  locale: "en" as "en" | "ar",
}));

vi.mock("@/lib/i18n/I18nProvider", async () => {
  const enMod = await vi.importActual<typeof import("@/lib/i18n/en")>("@/lib/i18n/en");
  const arMod = await vi.importActual<typeof import("@/lib/i18n/ar")>("@/lib/i18n/ar");
  return {
    useI18n: () => ({
      locale: state.locale,
      t: state.locale === "ar" ? arMod.default : enMod.default,
    }),
  };
});
vi.mock("@/lib/use-team-context", () => ({
  useTeamContext: () => ({ data: state.team }),
}));
vi.mock("@/lib/api-rag", () => ({
  apiFetch: vi.fn(async (url: string) => {
    if (String(url).startsWith("/api/v1/channels")) return { channels: [] };
    if (String(url).includes("/dialects")) return { dialects: [] };
    if (String(url).includes("/tones")) return [];
    return {};
  }),
}));
vi.mock("@/lib/api-profile", () => ({
  getProfile: vi.fn(async () => ({})),
  updateProfile: vi.fn(async () => ({})),
}));
vi.mock("@/lib/api-meta", () => ({
  fetchMetaConnections: vi.fn(async () => ({ connections: [] })),
  disconnectMeta: vi.fn(async () => ({})),
}));
vi.mock("@/lib/api-account", () => ({
  fetchDeletionState: vi.fn(async () => ({})),
  requestPersonalDataDeletion: vi.fn(async () => ({})),
  cancelPersonalDataDeletion: vi.fn(async () => ({})),
}));
vi.mock("@/components/Breadcrumbs", () => ({
  default: () => <div data-testid="breadcrumbs" />,
}));
vi.mock("@/components/LogoLoader", () => ({
  default: () => <div data-testid="logo-loader" />,
}));
vi.mock("@/components/leads/LeadSettingsSection", () => ({
  default: () => <div data-testid="lead-settings" />,
}));
vi.mock("@/components/integrations/McpConnections", () => ({
  default: () => <div data-testid="mcp-connections" />,
}));
vi.mock("@/components/billing/PlanGate", () => ({
  default: ({ children }: { children?: ReactNode }) => (
    <div data-testid="plan-gate">{children}</div>
  ),
}));
vi.mock("@/app/dashboard/channels/page", () => ({
  default: ({ embedded }: { embedded?: boolean }) => (
    <div data-testid="channels-page" data-embedded={String(Boolean(embedded))} />
  ),
}));
vi.mock("@/components/channels/whatsapp/WhatsAppHub", () => ({
  WhatsAppHubSuspense: () => <div data-testid="whatsapp-hub" />,
}));
vi.mock("@/components/channels/instagram/InstagramHub", () => ({
  default: () => <div data-testid="instagram-hub" />,
}));
vi.mock("@/components/channels/facebook/FacebookHub", () => ({
  default: () => <div data-testid="facebook-hub" />,
}));
vi.mock("@/components/channels/x/XHub", () => ({
  default: () => <div data-testid="x-hub" />,
}));
vi.mock("@/app/dashboard/channels/foodics/page", () => ({
  default: ({
    embedded,
    availableTabs,
    initialTab,
  }: {
    embedded?: boolean;
    availableTabs?: string[];
    initialTab?: string;
  }) => (
    <div
      data-testid="foodics-embed"
      data-embedded={String(Boolean(embedded))}
      data-tabs={(availableTabs || []).join(",")}
      data-initial={initialTab || ""}
    />
  ),
}));
vi.mock("@/app/dashboard/verification/page", () => ({
  default: () => <div data-testid="verification-page" />,
}));
vi.mock("@/app/dashboard/profile/page", () => ({
  default: ({ embedded }: { embedded?: boolean }) => (
    <div data-testid="profile-page" data-embedded={String(Boolean(embedded))} />
  ),
}));
vi.mock("@/app/dashboard/team/page", () => ({
  default: ({ embedded }: { embedded?: boolean }) => (
    <div data-testid="team-page" data-embedded={String(Boolean(embedded))} />
  ),
}));
vi.mock("@/app/dashboard/memory/page", () => ({
  default: () => <div data-testid="memory-page" />,
}));
vi.mock("@/app/dashboard/databank/page", () => ({
  default: () => <div data-testid="databank-page" />,
}));
vi.mock("@/app/dashboard/databank/new/page", () => ({
  default: () => <div data-testid="databank-new-page" />,
}));
vi.mock("@/app/dashboard/business-intake/BusinessIntakeView", () => ({
  default: () => <div data-testid="business-intake" />,
}));
vi.mock("@/app/dashboard/reviews/playground/page", () => ({
  default: () => <div data-testid="playground-page" />,
}));
vi.mock("@/app/dashboard/billing/page", () => ({
  default: () => <div data-testid="billing-page" />,
}));
vi.mock("@/app/dashboard/usage/page", () => ({
  default: () => <div data-testid="usage-page" />,
}));
vi.mock("@/app/dashboard/plans/page", () => ({
  default: () => <div data-testid="plans-page" />,
}));
vi.mock("@/app/dashboard/billing/credit/page", () => ({
  default: () => <div data-testid="credit-page" />,
}));
vi.mock("@/app/dashboard/billing/topup/page", () => ({
  default: () => <div data-testid="topup-page" />,
}));

import SettingsPage from "./page";

function renderSettings(path = "/dashboard/settings") {
  window.history.replaceState({}, "", path);
  const client = new QueryClient({
    defaultOptions: {
      queries: { retry: false, gcTime: 0 },
      mutations: { retry: false },
    },
  });
  return render(
    <QueryClientProvider client={client}>
      <SettingsPage />
    </QueryClientProvider>,
  );
}

const STAFF: WorkspaceContext = {
  is_owner: false,
  permissions: ["reviews.view"],
  role_name: "Agent",
  channel_overrides: {},
};
const TEAM_VIEWER: WorkspaceContext = {
  is_owner: false,
  permissions: ["team.view"],
  role_name: "Agent",
  channel_overrides: {},
};
const MANAGER: WorkspaceContext = {
  is_owner: false,
  permissions: ["settings.view", "locations.view"],
  role_name: "Branch Manager",
  channel_overrides: {},
};
const OWNER: WorkspaceContext = {
  is_owner: true,
  permissions: [],
  role_name: "Owner",
  channel_overrides: {},
};
const ADMIN: WorkspaceContext = {
  is_owner: false,
  permissions: ["settings.view", "team.manage"],
  role_name: "Admin",
  channel_overrides: {},
};

beforeEach(() => {
  state.team = OWNER;
  state.locale = "en";
});

afterEach(() => {
  cleanup();
  window.history.replaceState({}, "", "/");
});

describe("Settings access gate", () => {
  it("shows the forbidden state to non-owner staff without a profile/team view", async () => {
    state.team = STAFF;
    renderSettings("/dashboard/settings");

    expect(await screen.findByRole("heading", { name: en.permissions.title })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: en.permissions.goBack })).toHaveAttribute(
      "href",
      "/dashboard",
    );
    expect(screen.queryByRole("tablist", { name: en.reviews.settings.tabs.sectionsAria })).toBeNull();
    expect(screen.queryByTestId("profile-page")).toBeNull();
    expect(screen.queryByTestId("team-page")).toBeNull();
  });

  it("lets a non-owner member open only their own profile without flashing forbidden", async () => {
    state.team = STAFF;
    renderSettings("/dashboard/settings?tab=accountTeam&view=profile");

    // Query params are read in the mount effect before the gate runs, so a
    // permitted profile URL never renders the forbidden state.
    expect(screen.queryByText(en.permissions.title)).toBeNull();
    expect(await screen.findByTestId("profile-page")).toBeInTheDocument();
    expect(screen.queryByRole("tablist", { name: en.reviews.settings.tabs.sectionsAria })).toBeNull();
  });

  it("allows the team directory only when the member holds team.view or team.manage", async () => {
    state.team = STAFF;
    const first = renderSettings("/dashboard/settings?tab=accountTeam&view=members");
    expect(await screen.findByRole("heading", { name: en.permissions.title })).toBeInTheDocument();
    expect(screen.queryByTestId("team-page")).toBeNull();
    first.unmount();

    state.team = TEAM_VIEWER;
    renderSettings("/dashboard/settings?tab=accountTeam&view=members");
    expect(await screen.findByTestId("team-page")).toBeInTheDocument();
    expect(screen.queryByRole("tablist", { name: en.reviews.settings.tabs.sectionsAria })).toBeNull();
  });

  it("keeps Managers out of Settings tabs while still allowing their own profile", async () => {
    state.team = MANAGER;
    const denied = renderSettings("/dashboard/settings?tab=connections");
    expect(await screen.findByRole("heading", { name: en.permissions.title })).toBeInTheDocument();
    denied.unmount();

    state.team = MANAGER;
    renderSettings("/dashboard/settings?tab=accountTeam&view=profile");
    expect(await screen.findByTestId("profile-page")).toBeInTheDocument();
    expect(screen.queryByRole("tablist", { name: en.reviews.settings.tabs.sectionsAria })).toBeNull();
  });

  it("treats Admin roles and team.manage holders as owner tier and renders the four tabs", async () => {
    state.team = ADMIN;
    const first = renderSettings("/dashboard/settings");
    expect(
      await screen.findByRole("tablist", { name: en.reviews.settings.tabs.sectionsAria }),
    ).toBeInTheDocument();
    expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual([
      en.ia.tabs.accountTeam,
      en.ia.tabs.connections,
      en.ia.tabs.aiAutomations,
      en.ia.tabs.planBilling,
    ]);
    first.unmount();

    state.team = {
      is_owner: false,
      permissions: ["billing.manage"],
      role_name: "Billing",
      channel_overrides: {},
    };
    renderSettings("/dashboard/settings");
    expect(
      await screen.findByRole("tablist", { name: en.reviews.settings.tabs.sectionsAria }),
    ).toBeInTheDocument();
  });
});

describe("Settings IA routing", () => {
  it("keeps account data, channel data deletion and privacy together on Account data", async () => {
    renderSettings("/dashboard/settings?tab=accountTeam");
    expect(await screen.findByRole("tab", { name: en.reviews.settings.tabs.accountData })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(await screen.findByText("Business country")).toBeInTheDocument();
    expect(await screen.findByText(en.reviews.settings.danger.title)).toBeInTheDocument();
    expect(await screen.findByText(en.reviews.settings.privacy.title)).toBeInTheDocument();
    expect(screen.queryByTestId("channels-page")).not.toBeInTheDocument();
  });

  it("does not show account data, deletion or privacy on Profile or Team", async () => {
    const profile = renderSettings("/dashboard/settings?tab=accountTeam&view=profile");
    expect(await screen.findByTestId("profile-page")).toBeInTheDocument();
    expect(screen.queryByText(en.reviews.settings.danger.title)).not.toBeInTheDocument();
    expect(screen.queryByText(en.reviews.settings.privacy.title)).not.toBeInTheDocument();
    expect(screen.queryByText("Business country")).not.toBeInTheDocument();
    profile.unmount();

    renderSettings("/dashboard/settings?tab=accountTeam&view=members");
    expect(await screen.findByTestId("team-page")).toBeInTheDocument();
    expect(screen.queryByText(en.reviews.settings.danger.title)).not.toBeInTheDocument();
    expect(screen.queryByText(en.reviews.settings.privacy.title)).not.toBeInTheDocument();
  });

  it("embeds channels in Connections and keeps MCP on its own sub-tab", async () => {
    const first = renderSettings("/dashboard/settings?tab=connections");
    const channels = await screen.findByTestId("channels-page");
    expect(channels).toHaveAttribute("data-embedded", "true");
    expect(screen.queryByTestId("mcp-connections")).not.toBeInTheDocument();
    expect(screen.queryByText(en.reviews.settings.danger.title)).not.toBeInTheDocument();
    expect(screen.queryByText(en.reviews.settings.privacy.title)).not.toBeInTheDocument();
    first.unmount();

    renderSettings("/dashboard/settings?tab=connections&view=api");
    expect(await screen.findByTestId("mcp-connections")).toBeInTheDocument();
    expect(screen.queryByTestId("channels-page")).not.toBeInTheDocument();
  });

  it("renders Profile and Team embedded under the Account & team sub-tabs", async () => {
    const profile = renderSettings("/dashboard/settings?tab=accountTeam&view=profile");
    expect(await screen.findByTestId("profile-page")).toHaveAttribute(
      "data-embedded",
      "true",
    );
    expect(
      screen.getByRole("tablist", { name: en.ia.tabs.accountTeam }),
    ).toBeInTheDocument();
    profile.unmount();

    renderSettings("/dashboard/settings?tab=accountTeam&view=members");
    expect(await screen.findByTestId("team-page")).toHaveAttribute(
      "data-embedded",
      "true",
    );
  });

  it("puts the Settings tabs on the right side of an inset header", async () => {
    renderSettings("/dashboard/settings");
    const tablist = await screen.findByRole("tablist", {
      name: en.reviews.settings.tabs.sectionsAria,
    });
    expect(tablist.className).toContain("sm:flex-none");
    expect(tablist.parentElement?.className).toContain("justify-between");
    const header = tablist.parentElement?.parentElement;
    expect(header?.className).toContain("mx-4");
    expect(header?.className).toContain("sm:mx-6");
    expect(header?.className).toContain("rounded-[8px]");
  });

  it("maps legacy tab aliases and opens the matching sub-view", async () => {
    renderSettings("/dashboard/settings?tab=billing&view=plans");

    expect(
      await screen.findByRole("tablist", { name: en.reviews.settings.tabs.sectionsAria }),
    ).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: en.ia.tabs.planBilling })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(await screen.findByTestId("plans-page")).toBeInTheDocument();
  });

  it("exposes Verification as a Connections sub-tab and renders it from the new IA URL", async () => {
    renderSettings("/dashboard/settings?tab=connections&view=verification");
    expect(await screen.findByTestId("verification-page")).toBeInTheDocument();
    expect(screen.queryByTestId("channels-page")).toBeNull();
    const subTabs = screen.getByRole("tablist", { name: en.ia.tabs.connections });
    expect(
      within(subTabs)
        .getAllByRole("tab")
        .map((tab) => tab.textContent),
    ).toEqual([
      en.nav.channels,
      en.ia.features.apiMcp,
      en.ia.features.verification,
    ]);
    expect(
      within(subTabs).getByRole("tab", { name: en.ia.features.verification }),
    ).toHaveAttribute("aria-selected", "true");

    fireEvent.click(
      within(subTabs).getByRole("tab", { name: en.nav.channels }),
    );
    expect(await screen.findByTestId("channels-page")).toBeInTheDocument();
    expect(screen.queryByTestId("verification-page")).toBeNull();
  });

  it("embeds Foodics in Settings with branches/settings only, defaulting to the connection", async () => {
    const first = renderSettings("/dashboard/settings?tab=connections&channel=foodics");
    const embed = await screen.findByTestId("foodics-embed");
    expect(embed).toHaveAttribute("data-embedded", "true");
    expect(embed).toHaveAttribute("data-tabs", "branches,settings");
    expect(embed).toHaveAttribute("data-initial", "settings");
    expect(screen.getByTestId("plan-gate")).toContainElement(embed);
    first.unmount();

    renderSettings("/dashboard/settings?tab=connections&channel=foodics&view=branches");
    const branches = await screen.findByTestId("foodics-embed");
    expect(branches).toHaveAttribute("data-initial", "branches");
    expect(branches).toHaveAttribute("data-tabs", "branches,settings");
  });

  it("shows localized AI sub-view labels instead of untranslated keys", async () => {
    state.locale = "ar";
    renderSettings("/dashboard/settings?tab=aiAutomations");
    expect(
      await screen.findByRole("tablist", { name: ar.reviews.settings.tabs.sectionsAria }),
    ).toBeInTheDocument();
    for (const label of [
      ar.ia.features.memory,
      ar.ia.features.databank,
      ar.ia.features.businessIntake,
      ar.ia.features.playground,
    ]) {
      expect(await screen.findByRole("button", { name: label })).toBeInTheDocument();
    }
  });
});
