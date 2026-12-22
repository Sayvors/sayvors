import { describe, expect, it, vi } from "vitest";

import type { Dict } from "./i18n/en";
import { canAccess, permissionForPath, permissionHint } from "./permissions";

vi.mock("@/lib/api-rag", () => ({ apiFetch: vi.fn() }));

const T = { permissions: { navHint: "Ask a workspace admin" } } as unknown as Dict;

describe("permissionForPath", () => {
  it("maps top-level dashboard routes", () => {
    expect(permissionForPath("/dashboard/benchmark")).toBe("benchmark.view");
    expect(permissionForPath("/dashboard/reviews")).toBe("reviews.view");
    expect(permissionForPath("/dashboard/customer-feedback")).toBe("reviews.view");
  });

  it("matches nested routes and ignores trailing slashes", () => {
    expect(permissionForPath("/dashboard/benchmark/compare/")).toBe("benchmark.view");
    expect(permissionForPath("/dashboard/team/")).toBe("team.view");
  });

  it("does not match a sibling with the same prefix", () => {
    expect(permissionForPath("/dashboard/benchmarking")).toBeNull();
  });

  it("leaves unmapped routes ungated", () => {
    expect(permissionForPath("/dashboard")).toBeNull();
    expect(permissionForPath("/dashboard/billing")).toBeNull();
  });
});

describe("canAccess", () => {
  it("lets owners through even with an empty permission list", () => {
    expect(canAccess({ is_owner: true, permissions: [], channel_overrides: {} }, "benchmark.view")).toBe(true);
  });

  it("follows the member's permission list", () => {
    const ctx = { is_owner: false, permissions: ["benchmark.view"], channel_overrides: {} };
    expect(canAccess(ctx, "benchmark.view")).toBe(true);
    expect(canAccess(ctx, "benchmark.manage")).toBe(false);
  });

  it("fails closed while the context is unknown", () => {
    expect(canAccess(undefined, "benchmark.view")).toBe(false);
    expect(canAccess(null, "benchmark.view")).toBe(false);
  });

  it("treats an ungated route as allowed", () => {
    expect(canAccess(null, null)).toBe(true);
  });
});

describe("permissionHint", () => {
  const denied = { is_owner: false, permissions: [], channel_overrides: {} };

  it("stays silent while the context is unknown (no lock flash)", () => {
    expect(permissionHint(T, undefined, "benchmark.view")).toBeNull();
  });

  it("hints only when the role lacks the permission", () => {
    expect(permissionHint(T, denied, "benchmark.view")).toBe("Ask a workspace admin");
    expect(permissionHint(T, { ...denied, permissions: ["benchmark.view"] }, "benchmark.view")).toBeNull();
  });
});
