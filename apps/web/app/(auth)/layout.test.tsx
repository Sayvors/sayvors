import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";

import AuthLayout from "./layout";

describe("AuthLayout", () => {
  it("keeps the auth headline readable on the dark panel (M15)", () => {
    const { container } = render(
      <AuthLayout>
        <div>child</div>
      </AuthLayout>,
    );

    const heading = screen.getByRole("heading", { level: 1, name: /every branch\.\s*one voice\./i });
    // Inline color beats the global h1 { color: var(--foreground) } rule.
    expect(heading).toHaveStyle({ color: "#ffffff" });

    // Brand panel stays dark (Ink) — no plum/custom gradient background.
    const aside = container.querySelector("aside");
    expect(aside).not.toBeNull();
    expect(aside?.className).toContain("bg-ink");
    expect(aside?.className).not.toContain("bg-[#2A172D]");
  });

  it("keeps Home link and mobile logo apart (M18)", () => {
    render(
      <AuthLayout>
        <div>child</div>
      </AuthLayout>,
    );

    const home = screen.getByRole("link", { name: /home/i });
    expect(home).toHaveAttribute("href", "https://sayvors.com");

    // Home link lives in the top bar, not absolutely pinned to the same
    // point as the logo (the old layout used absolute left-6 top-6 for both).
    expect(home.className).not.toContain("absolute");
    const bar = home.parentElement;
    expect(bar).not.toBeNull();
    expect(bar?.className).toContain("justify-between");

    // Mobile logo is present but confined to the mobile-only container.
    const logos = screen.getAllByRole("img", { name: "Sayvors" });
    const mobileLogo = logos.find((img) => img.parentElement?.className.includes("lg:hidden"));
    expect(mobileLogo).toBeDefined();
  });
});
