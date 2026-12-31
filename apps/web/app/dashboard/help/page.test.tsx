import { cleanup, render, screen } from "@testing-library/react";
import type { ComponentProps } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import en from "@/lib/i18n/en";
import ar from "@/lib/i18n/ar";

const state = vi.hoisted(() => ({ locale: "en" as "en" | "ar" }));

vi.mock("next/link", () => ({
  default: ({ href, children, ...props }: ComponentProps<"a">) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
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
vi.mock("@/lib/chat-store", () => ({ setChatOpen: vi.fn() }));

import HelpPage from "./page";

afterEach(() => {
  cleanup();
  state.locale = "en";
});

describe("Help hub", () => {
  it("shows one Ask Sayvors entry point and no tour/guide-bar prompts", () => {
    render(<HelpPage />);

    expect(screen.getByRole("heading", { name: "Help & guides" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Ask Sayvors now" })).toBeInTheDocument();
    // Connection CTAs point at the new Settings Connections surface.
    expect(screen.getAllByRole("link", { name: /Open Connections/ }).length).toBeGreaterThan(0);
    expect(screen.queryByText(/Open Channels/i)).not.toBeInTheDocument();

    // Tour / per-page guide bar cleanup.
    expect(screen.queryByText(/Take a tour/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Restart tour/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/guide bar/i)).not.toBeInTheDocument();
  });

  it("renders Arabic copy without tour references and uses the Connections label", () => {
    state.locale = "ar";
    render(<HelpPage />);

    expect(screen.getByRole("heading", { name: "المساعدة والأدلة" })).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: /فتح الاتصالات/ }).length).toBeGreaterThan(0);
    expect(screen.queryByText(/فتح القنوات/)).not.toBeInTheDocument();
    expect(screen.queryByText(/جولة/)).not.toBeInTheDocument();
    expect(screen.queryByText(/شريط دليل/)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "اسأل سايفورز الآن" })).toBeInTheDocument();
  });
});
