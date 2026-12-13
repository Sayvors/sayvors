import { beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "./api-rag";
import { fetchMetaAssets } from "./api-meta";
import { fetchPublishTargets } from "./publish-targets";

vi.mock("./api-rag", () => ({ apiFetch: vi.fn() }));
vi.mock("./api-meta", () => ({ fetchMetaAssets: vi.fn() }));

const mockedFetch = vi.mocked(apiFetch);
const mockedAssets = vi.mocked(fetchMetaAssets);

beforeEach(() => {
  vi.clearAllMocks();
  mockedFetch.mockResolvedValue({
    channels: [
      {
        id: "ig-ch", platform: "instagram", platform_user_id: "178",
        display_name: "my_shop", listing_id: null, status: "active",
      },
      {
        id: "g-ch", platform: "google_reviews", platform_user_id: "acc",
        display_name: "Jubail", listing_id: "loc-1", status: "active",
      },
    ],
  } as never);
  mockedAssets.mockResolvedValue({ assets: [] } as never);
});

describe("publish destinations", () => {
  it("includes connected Instagram channels even when discovery returns nothing", async () => {
    const set = await fetchPublishTargets();

    expect(set.social).toContainEqual(
      expect.objectContaining({
        id: "instagram:178",
        platform: "instagram",
        name: "my_shop",
      }),
    );
    expect(set.google[0]).toMatchObject({ id: "google:g-ch", locationId: "loc-1" });
  });

  it("does not duplicate an account that is both an asset and a channel", async () => {
    mockedAssets.mockImplementation((async (provider: string) =>
      provider === "instagram"
        ? {
            assets: [
              {
                asset_type: "account", active: true, external_asset_id: "178",
                name: "Shop", username: "my_shop",
              },
            ],
          }
        : { assets: [] }) as never);

    const set = await fetchPublishTargets();

    expect(set.social.filter((t) => t.platform === "instagram")).toHaveLength(1);
  });
});
