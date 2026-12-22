import { cleanup, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const auth = vi.hoisted(() => ({ useAuth: vi.fn() }));
const reactQuery = vi.hoisted(() => ({ useQuery: vi.fn() }));

vi.mock("@/lib/auth-context", () => auth);
vi.mock("@tanstack/react-query", () => reactQuery);
vi.mock("@/lib/api-jobs", () => ({
  fetchActiveUiJobs: vi.fn().mockResolvedValue([]),
}));

import JobProgressProvider from "./JobProgressProvider";

beforeEach(() => {
  vi.clearAllMocks();
  reactQuery.useQuery.mockReturnValue({ data: [] });
});

afterEach(() => cleanup());

describe("JobProgressProvider polling", () => {
  it("does not poll active jobs before a user is authenticated", () => {
    auth.useAuth.mockReturnValue({ user: null, loading: false });
    render(
      <JobProgressProvider>
        <span>page</span>
      </JobProgressProvider>,
    );

    const options = reactQuery.useQuery.mock.calls[0][0];
    expect(options.enabled).toBe(false);
    expect(options.refetchInterval).toBe(false);
    expect(options.retry).toBe(false);
  });

  it("polls active jobs for an authenticated visible dashboard", () => {
    auth.useAuth.mockReturnValue({
      user: { id: "user-1", onboarded: true },
      loading: false,
    });
    render(
      <JobProgressProvider>
        <span>page</span>
      </JobProgressProvider>,
    );

    const options = reactQuery.useQuery.mock.calls[0][0];
    expect(options.enabled).toBe(true);
    expect(options.refetchInterval).toBe(3000);
  });
});
