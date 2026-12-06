import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

vi.mock("@/lib/i18n/I18nProvider", async () => {
  const en = await vi.importActual<typeof import("@/lib/i18n/en")>("@/lib/i18n/en");
  return {
    useI18n: () => ({ locale: "en", dir: "ltr", t: en.default }),
  };
});

import VerificationGuide from "./VerificationGuide";

describe("VerificationGuide", () => {
  it("shows the how-to-pass tips for an unverified branch", () => {
    render(<VerificationGuide verified={false} />);

    expect(screen.getByText("Get verified faster")).toBeInTheDocument();
    expect(screen.getByText("Connect your website in Search Console")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: /Open Search Console/ }),
    ).toHaveAttribute("href", "https://search.google.com/search-console");
    expect(screen.getByText("Don't edit while you wait")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Open verification" }),
    ).toHaveAttribute("href", "/dashboard/verification");
  });

  it("drops the header action where it would be a no-op", () => {
    render(<VerificationGuide verified actionHref={null} />);

    expect(screen.queryByRole("link", { name: "Open verification" })).not.toBeInTheDocument();
  });

  it("shows the keep-it tips for a verified branch, collapsed by default", async () => {
    const user = userEvent.setup();
    render(<VerificationGuide verified />);

    expect(screen.getByText("Keep your profile verified")).toBeInTheDocument();
    expect(screen.queryByText("Keep name and address stable")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Show tips" }));
    expect(screen.getByText("Keep name and address stable")).toBeInTheDocument();
  });

  it("collapses and expands the tips", async () => {
    const user = userEvent.setup();
    render(<VerificationGuide verified={false} />);

    await user.click(screen.getByRole("button", { name: "Hide tips" }));
    expect(screen.queryByText("Match your name exactly")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Show tips" }));
    expect(screen.getByText("Match your name exactly")).toBeInTheDocument();
  });
});
