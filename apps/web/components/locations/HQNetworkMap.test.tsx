import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import HQNetworkMap, { type NetworkLabels, type NetworkLocation } from "./HQNetworkMap";

const fakeMap = {
  fitBounds: vi.fn(),
  flyTo: vi.fn(),
  getZoom: vi.fn(() => 10),
};

vi.mock("react-leaflet", () => ({
  MapContainer: ({ children }: any) => <div data-testid="map">{children}</div>,
  TileLayer: () => <div data-testid="tiles" />,
  Polyline: () => <div data-testid="arc" />,
  Marker: ({ children, eventHandlers }: any) => (
    <div data-testid="marker" onClick={eventHandlers?.click}>
      {children}
    </div>
  ),
  Popup: ({ children }: any) => <div data-testid="popup">{children}</div>,
  useMap: () => fakeMap,
}));

vi.mock("leaflet", () => ({
  default: {
    divIcon: vi.fn(() => ({})),
    latLng: (lat: number, lng: number) => ({ lat, lng }),
    latLngBounds: () => ({ extend: vi.fn() }),
  },
}));

vi.mock("leaflet/dist/leaflet.css", () => ({}));

const labels: NetworkLabels = {
  title: "Business network",
  subtitle: "{count} connected",
  hq: "Sayvors HQ",
  hqDetail: "Headquarters",
  approximate: "Approximate",
  empty: "Connect a Google location",
  verified: "Verified",
  unverified: "Unverified",
  satellite: "Satellite",
  streets: "Streets",
  avgRating: "Avg {value}",
  totalReviews: "{count} reviews",
  reviewsWord: "reviews",
  verifiedCount: "{count} verified",
  openLocation: "Open location",
  zoomTo: "Zoom to branch",
  allLocations: "All locations ({count})",
  connect: "Connect a location",
  noRating: "No rating",
  nearHq: "Near HQ",
  all: "All locations",
};

const locations: NetworkLocation[] = [
  {
    id: "l1",
    name: "Al Malqa",
    address: "Al Malqa, Riyadh",
    rating: 4.5,
    reviews: 100,
    is_verified: true,
  },
  {
    id: "l2",
    name: "Malaz",
    address: "Malaz, Riyadh",
    rating: 4.0,
    reviews: 20,
    is_verified: false,
  },
];

describe("HQNetworkMap", () => {
  it("summarises network health at a glance", () => {
    render(<HQNetworkMap locations={locations} labels={labels} />);
    expect(screen.getByText("Avg 4.3")).toBeInTheDocument();
    expect(screen.getByText("120 reviews")).toBeInTheDocument();
    expect(screen.getByText("1 verified")).toBeInTheDocument();
  });

  it("opens an actionable detail panel when a branch marker is clicked", () => {
    render(<HQNetworkMap locations={locations} labels={labels} />);
    // Index 0 is HQ; branch markers follow.
    fireEvent.click(screen.getAllByTestId("marker")[1]);

    expect(screen.getByRole("region", { name: "Al Malqa" })).toBeInTheDocument();
    const open = screen.getByRole("link", { name: "Open location" });
    expect(open).toHaveAttribute(
      "href",
      "/dashboard/locations?channel=l1",
    );
    expect(
      screen.getByRole("button", { name: "Zoom to branch" }),
    ).toBeInTheDocument();
  });

  it("shows a connect action when there are no locations", () => {
    render(<HQNetworkMap locations={[]} labels={labels} />);
    expect(screen.queryByTestId("map")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Connect a location" })).toHaveAttribute(
      "href",
      "/dashboard/locations/new",
    );
  });
});
