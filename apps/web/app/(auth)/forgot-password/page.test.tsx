import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

const { forgotPassword } = vi.hoisted(() => ({ forgotPassword: vi.fn() }));

vi.mock("@/lib/auth-context", () => ({
  useAuth: () => ({ forgotPassword }),
}));

import ForgotPasswordPage from "./page";

beforeEach(() => {
  vi.clearAllMocks();
});

describe("ForgotPasswordPage", () => {
  it("shows a readable API validation message instead of [object Object]", async () => {
    forgotPassword.mockRejectedValue(
      new Error("value is not a valid email address: An email address must have an @-sign."),
    );
    const user = userEvent.setup();
    render(<ForgotPasswordPage />);

    await user.type(screen.getByPlaceholderText("you@example.com"), "owner@example.com");
    await user.click(screen.getByRole("button", { name: "Send Reset Link" }));

    expect(
      await screen.findByText("value is not a valid email address: An email address must have an @-sign."),
    ).toBeInTheDocument();
    expect(screen.queryByText("[object Object]")).not.toBeInTheDocument();
  });

  it("falls back to a generic message for a non-Error rejection", async () => {
    forgotPassword.mockRejectedValue({ detail: { unexpected: true } });
    const user = userEvent.setup();
    render(<ForgotPasswordPage />);

    await user.type(screen.getByPlaceholderText("you@example.com"), "owner@example.com");
    await user.click(screen.getByRole("button", { name: "Send Reset Link" }));

    expect(await screen.findByText("Something went wrong")).toBeInTheDocument();
    expect(screen.queryByText("[object Object]")).not.toBeInTheDocument();
  });
});
