import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import NotFound from "./not-found";

vi.mock("next/link", () => ({
  default: ({ href, children }: { href: string; children: React.ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}));

afterEach(() => {
  cleanup();
  window.localStorage.clear();
});

describe("404 page", () => {
  it("keeps the brand voice and offers real ways out", () => {
    render(<NotFound />);

    expect(
      screen.getByRole("heading", { name: "This page left the chat." }),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to dashboard" })).toHaveAttribute(
      "href",
      "/dashboard",
    );
    expect(screen.getByRole("link", { name: "Go home" })).toHaveAttribute("href", "/");
    expect(screen.getByText(/404 · page not found/i)).toBeInTheDocument();
  });

  it("does not leak the requested URL or an error", () => {
    render(<NotFound />);

    expect(document.body.textContent).not.toMatch(/http|stack|exception/i);
  });

  it("speaks Arabic and flips direction when that is the saved locale", async () => {
    window.localStorage.setItem("sayvors.locale", "ar");

    const { container } = render(<NotFound />);

    const main = container.querySelector("main");
    expect(await screen.findByText("هذه الصفحة غادرت المحادثة.")).toBeInTheDocument();
    expect(main).toHaveAttribute("dir", "rtl");
    expect(screen.getByRole("link", { name: "العودة إلى لوحة التحكم" })).toHaveAttribute(
      "href",
      "/dashboard",
    );
  });
});
