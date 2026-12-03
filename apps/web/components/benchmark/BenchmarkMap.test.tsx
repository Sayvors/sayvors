import { describe, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";

vi.mock("react-leaflet", () => ({
  MapContainer: ({ children, ...props }: any) => (
    <div data-testid="map-container" aria-label={props["aria-label"]}>
      {children}
    </div>
  ),
  TileLayer: () => <div data-testid="tile-layer" />,
  CircleMarker: ({ children }: any) => <div data-testid="marker">{children}</div>,
  Popup: ({ children }: any) => <div data-testid="popup">{children}</div>,
  Tooltip: ({ children }: any) => <div data-testid="tooltip">{children}</div>,
  useMap: () => ({
    setView: vi.fn(),
    fitBounds: vi.fn(),
    on: vi.fn(),
    off: vi.fn(),
    getZoom: vi.fn(() => 11),
    getContainer: vi.fn(() => document.createElement("div")),
  }),
}));

vi.mock("leaflet", () => ({
  default: {
    latLng: (lat: number, lng: number) => ({ lat, lng }),
    latLngBounds: () => ({ extend: vi.fn() }),
  },
  latLng: (lat: number, lng: number) => ({ lat, lng }),
  latLngBounds: () => ({ extend: vi.fn() }),
}));

vi.mock("leaflet/dist/leaflet.css", () => ({}));

import BenchmarkMap from "./BenchmarkMap";
import type { SavedPlace } from "@/lib/api-benchmark";

function place(id: string, lat: number | null, lng: number | null, reviews = 10): SavedPlace {
  return {
    id,
    place_id: id,
    label: `Business ${id}`,
    notes: null,
    name: `Business ${id}`,
    rating: 4.5,
    review_count: reviews,
    latitude: lat,
    longitude: lng,
    in_heatmap: true,
    in_bench_set: false,
    fetched_at: null,
    last_scrape_error: null,
    created_at: null,
  };
}

describe("BenchmarkMap", () => {
  it("shows an empty message when no locations have coordinates", () => {
    render(<BenchmarkMap places={[place("a", null, null)]} />);

    expect(screen.getByText(/No mapped locations/)).toBeInTheDocument();
    expect(screen.queryByTestId("map-container")).not.toBeInTheDocument();
  });

  it("renders markers for located businesses", () => {
    render(
      <BenchmarkMap
        places={[place("a", 24.7, 46.7, 12), place("b", 24.8, 46.8, 120)]}
      />,
    );

    expect(screen.getByTestId("map-container")).toBeInTheDocument();
    expect(screen.getAllByTestId("marker")).toHaveLength(2);
  });

  it("renders business details without injecting HTML", () => {
    render(<BenchmarkMap places={[place("<script>", 24.7, 46.7)]} />);

    expect(screen.getAllByText("Business <script>").length).toBeGreaterThan(0);
    expect(document.querySelector("script")).toBeNull();
  });
});
