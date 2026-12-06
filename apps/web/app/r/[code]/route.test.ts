import { afterEach, describe, expect, it, vi } from "vitest";

import { GET } from "./route";

function call(code: string) {
  return GET(new Request(`http://localhost:3000/r/${code}`) as never, {
    params: Promise.resolve({ code }),
  });
}

function apiReturns(body: unknown, status = 200) {
  const fetchMock = vi.fn(async () =>
    new Response(JSON.stringify(body), { status }),
  );
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("public short review link", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("redirects to the WhatsApp destination the API resolves", async () => {
    const fetchMock = apiReturns({
      url: "https://wa.me/15556259436?text=%23K7M2QX",
    });

    const res = await call("K7M2QX");

    expect(res.status).toBe(302);
    expect(res.headers.get("location")).toBe(
      "https://wa.me/15556259436?text=%23K7M2QX",
    );
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining("/api/v1/public/handoff/K7M2QX"),
      expect.objectContaining({ cache: "no-store" }),
    );
  });

  it("encodes the code instead of letting it shape the API path", async () => {
    const fetchMock = apiReturns({ url: "https://wa.me/15556259436" });

    await call("../admin");

    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining("/handoff/..%2Fadmin"),
      expect.anything(),
    );
  });

  it("never redirects off WhatsApp, even if the API says so", async () => {
    apiReturns({ url: "https://evil.example/phish" });

    const res = await call("K7M2QX");

    expect(res.headers.get("location")).toBe("http://localhost:3000/");
  });

  it("falls back home when the code is unknown", async () => {
    apiReturns({ detail: "Unknown link" }, 404);

    const res = await call("K7M2QX");

    expect(res.headers.get("location")).toBe("http://localhost:3000/");
  });

  it("falls back home when the API is unreachable", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Promise.reject(new Error("down"))));

    const res = await call("K7M2QX");

    expect(res.headers.get("location")).toBe("http://localhost:3000/");
  });

  it("rejects a bare number URL that is not https", async () => {
    apiReturns({ url: "http://wa.me/15556259436" });

    const res = await call("K7M2QX");

    expect(res.headers.get("location")).toBe("http://localhost:3000/");
  });
});
