import { describe, expect, it } from "vitest";

import {
  describeMcpScopes,
  isReadOnlyRequest,
  scopeShortLabel,
} from "./mcp-scopes";

describe("MCP scope copy", () => {
  it("keeps the read-only consent copy for missing or read-only scopes", () => {
    expect(isReadOnlyRequest(undefined)).toBe(true);
    expect(isReadOnlyRequest([])).toBe(true);
    expect(isReadOnlyRequest(["sayvors:read"])).toBe(true);
    expect(describeMcpScopes(undefined, "en").badge).toBe("Read-only access");
    expect(describeMcpScopes(["sayvors:read"], "en").lines).toHaveLength(3);
    expect(describeMcpScopes(["sayvors:read"], "ar").allow).toBe(
      "السماح بالوصول للقراءة فقط",
    );
  });

  it("describes broader requested scopes without claiming read-only", () => {
    expect(
      isReadOnlyRequest(["sayvors:read", "sayvors:draft"]),
    ).toBe(false);
    const en = describeMcpScopes(
      ["sayvors:read", "sayvors:draft"],
      "en",
    );
    expect(en.badge).toBe("Access requested");
    expect(en.allow).toBe("Allow requested access");
    expect(en.lines.join(" ")).toContain("Prepare drafts");
    expect(en.lines.join(" ")).toContain("approval");

    const ar = describeMcpScopes(
      ["sayvors:read", "sayvors:draft"],
      "ar",
    );
    expect(ar.badge).toBe("صلاحيات مطلوبة");
    expect(ar.lines.join(" ")).toContain("مسودات");
  });

  it("labels each known scope and falls back to the raw id", () => {
    expect(scopeShortLabel("sayvors:read", "en")).toBe("Read-only");
    expect(scopeShortLabel("sayvors:draft", "ar")).toBe("مسودات");
    expect(scopeShortLabel("sayvors:future", "en")).toBe("sayvors:future");
  });
});
