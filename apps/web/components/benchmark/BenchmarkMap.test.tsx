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
    getPanes: vi.fn(() => ({ overlayPane: document.createElement("div") })),
    getSize: vi.fn(() => ({ x: 800, y: 420 })),
    latLngToContainerPoint: vi.fn(() => ({ x: 100, y: 100 })),
    removeLayer: vi.fn(),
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

vi.mock("leaflet.heat", () => ({
  HeatLayer: function HeatLayer(this: unknown) {
    return { addTo: vi.fn(), setOptions: vi.fn(), redraw: vi.fn() };
  },
}));

import BenchmarkMap, { type MapPlace } from "./BenchmarkMap";

function place(id: string, lat: number | null, lng: number | null, reviews = 10): MapPlace {
  return {
    id,
    place_id: id,
    name: `Business ${id}`,
    address: null,
    rating: 4.5,
    review_count: reviews,
    latitude: lat as number,
    longitude: lng as number,
  };
}

describe("BenchmarkMap", () => {
  it("shows an empty message when no locations have coordinates", () => {
    render(<BenchmarkMap places={[place("a", null, null)]} />);

    expect(screen.getByText(/No mapped locations/)).toBeInTheDocument();
    expect(screen.queryByTestId("map-container")).not.toBeInTheDocument();
  });

  it("renders markers for located businesses in markers variant", () => {
    render(
      <BenchmarkMap
        variant="markers"
        places={[place("a", 24.7, 46.7, 12), place("b", 24.8, 46.8, 120)]}
      />,
    );

    expect(screen.getByTestId("map-container")).toBeInTheDocument();
    expect(screen.getAllByTestId("marker")).toHaveLength(2);
  });

  it("renders the heatmap canvas in heatmap variant", () => {
    render(
      <BenchmarkMap
        variant="heatmap"
        places={[place("a", 24.7, 46.7, 12), place("b", 24.8, 46.8, 120)]}
      />,
    );

    expect(screen.getByTestId("map-container")).toBeInTheDocument();
    expect(screen.queryAllByTestId("marker")).toHaveLength(0);
  });

  it("renders business details without injecting HTML", () => {
    render(<BenchmarkMap variant="markers" places={[place("<script>", 24.7, 46.7)]} />);

    expect(screen.getAllByText("Business <script>").length).toBeGreaterThan(0);
    expect(document.querySelector("script")).toBeNull();
  });
});