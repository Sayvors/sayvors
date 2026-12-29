import { cleanup, render, screen, waitFor } from "@testing-library/react";
import type { ComponentProps } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import ar from "@/lib/i18n/ar";
import en from "@/lib/i18n/en";
import { sectionByKey, type DashboardSection } from "@/lib/dashboard-ia";
import type { WorkspaceContext } from "@/lib/permissions";

const mocks = vi.hoisted(() => ({
  loadWorkspaceContext: vi.fn(),
  getEntitlements: vi.fn(),
}));
const localeState = vi.hoisted(() => ({ locale: "en" as "en" | "ar" }));

vi.mock("@/lib/permissions", () => ({
  loadWorkspaceContext: mocks.loadWorkspaceContext,
}));
vi.mock("@/lib/api-billing", () => ({
  getEntitlements: mocks.getEntitlements,
}));
vi.mock("@/lib/i18n/I18nProvider", async () => {
  const enMod = await vi.importActual<typeof import("@/lib/i18n/en")>("@/lib/i18n/en");
  const arMod = await vi.importActual<typeof import("@/lib/i18n/ar")>("@/lib/i18n/ar");
  return {
    useI18n: () => ({
      locale: localeState.locale,
      t: localeState.locale === "ar" ? arMod.default : enMod.default,
    }),
  };
});
vi.mock("next/link", () => ({
  default: ({ href, children, ...props }: ComponentProps<"a">) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

import SectionUpgradeCard from "./SectionUpgradeCard";
import { SectionForbidden, useSectionAccess } from "./SectionGate";

function Probe({ section }: { section: DashboardSection }) {
  const access = useSectionAccess(section);
  return (
    <div>
      <span data-testid="role">{String(access.roleAllowed)}</span>
      <span data-testid="package">{String(access.packageAllowed)}</span>
      <span data-testid="guard-tab">{String(access.tabAllowed(["guard"]))}</span>
      <span data-testid="brand-tab">{String(access.tabAllowed(["brand_protection"]))}</span>
      <span data-testid="ready">{String(access.ready)}</span>
    </div>
  );
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

const PROTECTION = sectionByKey("protection");
const CUSTOMERS = sectionByKey("customers");

beforeEach(() => {
  vi.clearAllMocks();
  localeState.locale = "en";
});

afterEach(() => {
  cleanup();
});

describe("useSectionAccess", () => {
  it("fails open while role and entitlements are still loading (and needs no QueryClient)", async () => {
    const context = deferred<WorkspaceContext | null>();
    const entitlements = deferred<{ features: Record<string, boolean> }>();
    mocks.loadWorkspaceContext.mockReturnValue(context.promise);
    mocks.getEntitlements.mockReturnValue(entitlements.promise);

    render(<Probe section={PROTECTION} />);

    expect(screen.getByTestId("role")).toHaveTextContent("true");
    expect(screen.getByTestId("package")).toHaveTextContent("true");
    expect(screen.getByTestId("guard-tab")).toHaveTextContent("true");
    expect(screen.getByTestId("ready")).toHaveTextContent("false");
  });

  it("denies manager sections to a Staff role", async () => {
    mocks.loadWorkspaceContext.mockResolvedValue({
      is_owner: false,
      permissions: ["reviews.view"],
      channel_overrides: {},
      role_name: "Agent",
    } satisfies WorkspaceContext);
    mocks.getEntitlements.mockResolvedValue({
      features: { guard: true, brand_protection: true },
    });

    const { rerender } = render(<Probe section={PROTECTION} />);
    await waitFor(() => expect(screen.getByTestId("ready")).toHaveTextContent("true"));
    expect(screen.getByTestId("role")).toHaveTextContent("false");

    rerender(<Probe section={CUSTOMERS} />);
    expect(screen.getByTestId("role")).toHaveTextContent("true");
  });

  it("allows manager sections for Managers and evaluates package/tab features", async () => {
    mocks.loadWorkspaceContext.mockResolvedValue({
      is_owner: false,
      permissions: [],
      channel_overrides: {},
      role_name: "Branch Manager",
    } satisfies WorkspaceContext);
    mocks.getEntitlements.mockResolvedValue({
      features: { guard: true, brand_protection: false },
    });

    render(<Probe section={PROTECTION} />);
    await waitFor(() => expect(screen.getByTestId("ready")).toHaveTextContent("true"));

    expect(screen.getByTestId("role")).toHaveTextContent("true");
    expect(screen.getByTestId("package")).toHaveTextContent("true");
    expect(screen.getByTestId("guard-tab")).toHaveTextContent("true");
    expect(screen.getByTestId("brand-tab")).toHaveTextContent("false");
  });

  it("blocks the section when no package feature is enabled", async () => {
    mocks.loadWorkspaceContext.mockResolvedValue({
      is_owner: true,
      permissions: [],
      channel_overrides: {},
    } satisfies WorkspaceContext);
    mocks.getEntitlements.mockResolvedValue({
      features: { guard: false, brand_protection: false },
    });

    render(<Probe section={PROTECTION} />);
    await waitFor(() => expect(screen.getByTestId("ready")).toHaveTextContent("true"));
    expect(screen.getByTestId("role")).toHaveTextContent("true");
    expect(screen.getByTestId("package")).toHaveTextContent("false");
  });

  it("fails open when context or entitlements fail or return malformed data", async () => {
    mocks.loadWorkspaceContext.mockRejectedValue(new Error("offline"));
    mocks.getEntitlements.mockRejectedValue(new Error("offline"));

    render(<Probe section={PROTECTION} />);
    await waitFor(() => expect(mocks.loadWorkspaceContext).toHaveBeenCalled());
    await waitFor(() => expect(mocks.getEntitlements).toHaveBeenCalled());
    await waitFor(() => {
      // Both promises settled; state stays at the fail-open defaults.
      expect(screen.getByTestId("role")).toHaveTextContent("true");
      expect(screen.getByTestId("package")).toHaveTextContent("true");
      expect(screen.getByTestId("ready")).toHaveTextContent("false");
    });
  });

  it("treats an invalid context payload as unknown rather than denying", async () => {
    mocks.loadWorkspaceContext.mockResolvedValue({ is_owner: "yes" } as unknown as WorkspaceContext);
    mocks.getEntitlements.mockResolvedValue({ features: null as unknown as Record<string, boolean> });

    render(<Probe section={PROTECTION} />);
    await waitFor(() => expect(mocks.loadWorkspaceContext).toHaveBeenCalled());
    expect(screen.getByTestId("role")).toHaveTextContent("true");
    expect(screen.getByTestId("package")).toHaveTextContent("true");
    expect(screen.getByTestId("ready")).toHaveTextContent("false");
  });
});

describe("SectionForbidden", () => {
  it("renders a localized denial with a way back to the dashboard", () => {
    render(<SectionForbidden />);
    expect(screen.getByRole("heading", { name: en.permissions.title })).toBeInTheDocument();
    expect(screen.getByText(en.permissions.body)).toBeInTheDocument();
    const link = screen.getByRole("link", { name: en.permissions.goBack });
    expect(link).toHaveAttribute("href", "/dashboard");
  });

  it("uses Arabic copy in RTL locales", () => {
    localeState.locale = "ar";
    render(<SectionForbidden />);
    expect(screen.getByRole("heading", { name: ar.permissions.title })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: ar.permissions.goBack })).toHaveAttribute(
      "href",
      "/dashboard",
    );
  });
});

describe("SectionUpgradeCard", () => {
  it("shows one contextual upgrade card linking to plans", () => {
    render(<SectionUpgradeCard sectionLabel="Protection" />);
    const status = screen.getByRole("status", { name: en.ia.upgradeTitle });
    expect(status).toBeInTheDocument();
    expect(screen.getByText("Protection")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: en.ia.upgradeTitle })).toBeInTheDocument();
    expect(screen.getByText(en.ia.upgradeBody)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: en.ia.seePlans })).toHaveAttribute(
      "href",
      "/dashboard/settings?tab=planBilling&view=plans",
    );
    expect(screen.getAllByRole("link")).toHaveLength(1);
  });

  it("accepts a custom plans destination and renders Arabic copy", () => {
    localeState.locale = "ar";
    render(<SectionUpgradeCard sectionLabel="النمو" plansHref="/dashboard/settings?tab=planBilling" />);
    expect(screen.getByRole("status", { name: ar.ia.upgradeTitle })).toBeInTheDocument();
    expect(screen.getByText(ar.ia.upgradeBody)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: ar.ia.seePlans })).toHaveAttribute(
      "href",
      "/dashboard/settings?tab=planBilling",
    );
  });
});
