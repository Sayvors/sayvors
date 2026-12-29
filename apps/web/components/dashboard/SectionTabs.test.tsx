import { cleanup, render, screen } from "@testing-library/react";
import type { ComponentProps } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("next/link", () => ({
  default: ({ href, children, scroll: _scroll, ...props }: ComponentProps<"a"> & { scroll?: boolean }) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

import SectionTabs from "./SectionTabs";

afterEach(cleanup);

const TABS = [
  { key: "inbox", label: "Inbox", href: "/dashboard/customers?tab=inbox", active: true },
  {
    key: "reviewRequests",
    label: "Review requests",
    href: "/dashboard/customers?tab=reviewRequests",
  },
  {
    key: "customersLeads",
    label: "Customers & leads",
    href: "/dashboard/customers?tab=customersLeads",
  },
];

describe("SectionTabs", () => {
  it("renders deep-linkable tabs with the active state", () => {
    render(<SectionTabs tabs={TABS} ariaLabel="Customers" />);
    const tablist = screen.getByRole("tablist", { name: "Customers" });
    expect(tablist).toBeInTheDocument();
    expect(tablist.className).toContain("overflow-x-auto");
    expect(tablist.className).toContain("mb-4");

    const tabs = screen.getAllByRole("tab");
    expect(tabs.map((tab) => tab.textContent)).toEqual([
      "Inbox",
      "Review requests",
      "Customers & leads",
    ]);
    expect(tabs[0]).toHaveAttribute("aria-selected", "true");
    expect(tabs[0]).toHaveAttribute("href", "/dashboard/customers?tab=inbox");
    expect(tabs[1]).toHaveAttribute("aria-selected", "false");
  });

  it("accepts a custom margin class so a compact header can drop the bottom gap", () => {
    render(
      <SectionTabs tabs={TABS} ariaLabel="Customers" className="mb-0 sm:mb-4" />,
    );
    expect(
      screen.getByRole("tablist", { name: "Customers" }).className,
    ).toContain("mb-0 sm:mb-4");
  });
});
