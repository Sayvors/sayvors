import { beforeEach, describe, expect, it, vi } from "vitest";

import { needsVideoProxy, resolveVideoSrc } from "./facebook-video";
import { API_BASE } from "./api-base";

const { apiFetch } = vi.hoisted(() => ({ apiFetch: vi.fn() }));

vi.mock("@/lib/api-rag", () => ({ apiFetch }));

const FB = "https://scontent.fruh6-1.fna.fbcdn.net/o1/v/t2/video.mp4?_nc_cat=1";
const OTHER = "https://cdn.example.com/clip.mp4";

beforeEach(() => {
  apiFetch.mockReset();
});

describe("needsVideoProxy", () => {
  it("marks Facebook CDN hosts for the proxy and leaves everything else alone", () => {
    expect(needsVideoProxy(FB)).toBe(true);
    expect(needsVideoProxy("https://video.xx.fbcdn.net/v.mp4")).toBe(true);
    expect(needsVideoProxy(OTHER)).toBe(false);
    // A lookalike host must not be proxied — the suffix match is on the
    // real hostname, not on the string containing "fbcdn".
    expect(needsVideoProxy("https://evil.example/fbcdn.net/v.mp4")).toBe(false);
    expect(needsVideoProxy("not a url")).toBe(false);
  });
});

describe("resolveVideoSrc", () => {
  it("returns non-Facebook sources untouched without calling the API", async () => {
    await expect(resolveVideoSrc(OTHER)).resolves.toBe(OTHER);
    expect(apiFetch).not.toHaveBeenCalled();
  });

  it("swaps a Facebook CDN URL for the signed proxy path", async () => {
    apiFetch.mockResolvedValue({
      url: "/api/v1/meta/facebook/video?url=x&exp=1&sig=y",
    });

    const out = await resolveVideoSrc(FB);

    expect(out).toBe(`${API_BASE}/api/v1/meta/facebook/video?url=x&exp=1&sig=y`);
    expect(apiFetch).toHaveBeenCalledWith(
      `/api/v1/meta/facebook/video-url?url=${encodeURIComponent(FB)}`,
      {},
      15_000,
    );
  });

  it("falls back to the original URL when minting fails, so the player can still show its own error state with a link out", async () => {
    apiFetch.mockRejectedValue(new Error("gateway down"));

    await expect(resolveVideoSrc(FB)).resolves.toBe(FB);
  });

  it("ignores a response that is not our proxy path", async () => {
    apiFetch.mockResolvedValue({ url: "/somewhere/else" });

    await expect(resolveVideoSrc(FB)).resolves.toBe(FB);
  });
});
