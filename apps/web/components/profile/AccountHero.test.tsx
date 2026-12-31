import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import en from "@/lib/i18n/en";
import type { Profile } from "@/lib/api-profile";

vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ t: en, locale: "en" }),
}));

import AccountHero from "./AccountHero";

afterEach(() => cleanup());

describe("AccountHero", () => {
  it("renders the membership year without a thousands separator", () => {
    const profile = {
      member_since: "2026-01-15T00:00:00+00:00",
      first_name: "Ada",
      last_name: "Khan",
      email: "ada@example.com",
    } as unknown as Profile;
    render(
      <AccountHero
        profile={profile}
        completion={80}
        busy={null}
        onUpload={vi.fn()}
        onSelectSource={vi.fn()}
        onRemoveAvatar={vi.fn()}
        onRemoveCover={vi.fn()}
      />,
    );
    expect(screen.getByText("Member since 2026")).toBeInTheDocument();
    expect(screen.queryByText("Member since 2,026")).not.toBeInTheDocument();
  });
});
