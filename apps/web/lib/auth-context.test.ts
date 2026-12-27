import { describe, expect, it } from "vitest";
import { apiErrorDetail } from "./auth-context";

describe("apiErrorDetail", () => {
  it("returns a string detail unchanged", () => {
    expect(apiErrorDetail({ detail: "Invalid token" }, "Request failed")).toBe("Invalid token");
  });

  it("formats FastAPI 422 array detail instead of [object Object]", () => {
    const body = {
      detail: [
        {
          type: "value_error",
          loc: ["body", "email"],
          msg: "value is not a valid email address: An email address must have an @-sign.",
        },
      ],
    };
    expect(apiErrorDetail(body, "Request failed")).toBe(
      "value is not a valid email address: An email address must have an @-sign.",
    );
  });

  it("joins multiple validation messages", () => {
    const body = {
      detail: [
        { msg: "Field required" },
        { msg: "String should have at least 8 characters" },
      ],
    };
    expect(apiErrorDetail(body, "Request failed")).toBe(
      "Field required; String should have at least 8 characters",
    );
  });

  it("reads an object detail's message", () => {
    expect(apiErrorDetail({ detail: { message: "Rate limited" } }, "Request failed")).toBe("Rate limited");
  });

  it("falls back instead of rendering an object", () => {
    expect(apiErrorDetail({ detail: { unexpected: true } }, "Request failed")).toBe("Request failed");
    expect(apiErrorDetail(null, "Request failed")).toBe("Request failed");
  });
});
