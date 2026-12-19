import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import L from "leaflet";
import HQNetworkMap, { type NetworkLabels, type NetworkLocation } from "./HQNetworkMap";

const fakeMap = {
  fitBounds: vi.fn(),
  flyTo: vi.fn(),
  setView: vi.fn(),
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

// The globe (three.js) is lazy-loaded via next/dynamic; stub it so the test
// never pulls WebGL. Clicking the stub selects the first branch, like a pin.
vi.mock("next/dynamic", () => ({
  default: () => (props: any) => (
    <div
      data-testid="globe"
      data-logos={props.points?.filter((p: any) => p.logoUrl).length ?? 0}
      onClick={() => props.onSelect?.(props.points?.[0]?.id)}
    >
      {props.points?.length ?? 0}
    </div>
  ),
}));

const labels: NetworkLabels = {
  title: "Business network",
  subtitle: "{count} connected",
  approximate: "Approximate",
  empty: "Connect a Google location",
  verified: "Verified",
  unverified: "Unverified",
  satellite: "Satellite",
  streets: "Streets",
  globe: "Globe",
  mapView: "Map",
  globeHint: "Drag to spin",
  globeUnavailable: "Globe unavailable",
  globeReset: "Reset globe",
  avgRating: "Avg {value}",
  totalReviews: "{count} reviews",
  reviewsWord: "reviews",
  verifiedCount: "{count} verified",
  openLocation: "Open location",
  zoomTo: "Zoom to branch",
  allLocations: "All locations ({count})",
  connect: "Connect a location",
  noRating: "No rating",
};

const locations: NetworkLocation[] = [
  {
    id: "l1",
    name: "Al Malqa",
    address: "Al Malqa, Riyadh",
    rating: 4.5,
    reviews: 100,
    is_verified: true,
    logoUrl: "https://cdn.sayvors.test/malqa-profile.jpg",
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
    fireEvent.click(screen.getByRole("button", { name: "Map" }));
    // Every marker is a real tenant location; there is no HQ marker.
    const markers = screen.getAllByTestId("marker");
    expect(markers).toHaveLength(locations.length);
    fireEvent.click(markers[0]);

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

  it("shows the globe by default and swaps to the flat map on toggle", () => {
    render(<HQNetworkMap locations={locations} labels={labels} />);
    expect(screen.getByTestId("globe")).toBeInTheDocument();
    expect(screen.getByTestId("globe")).toHaveTextContent("2");
    // Only Al Malqa carries a profile photo; Malaz falls back to initials.
    expect(screen.getByTestId("globe")).toHaveAttribute("data-logos", "1");
    expect(screen.queryByTestId("map")).not.toBeInTheDocument();
    // Map-only chrome is hidden in globe view.
    expect(screen.queryByRole("button", { name: "Satellite" })).not.toBeInTheDocument();
    expect(screen.getByText("Drag to spin")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Map" }));

    expect(screen.getByTestId("map")).toBeInTheDocument();
    expect(screen.queryByTestId("globe")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Satellite" })).toBeInTheDocument();
  });

  it("opens the same detail panel from a globe point click", () => {
    render(<HQNetworkMap locations={locations} labels={labels} />);
    fireEvent.click(screen.getByTestId("globe"));

    expect(screen.getByRole("region", { name: "Al Malqa" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open location" })).toHaveAttribute(
      "href",
      "/dashboard/locations?channel=l1",
    );
  });

  it("puts the branch profile photo on its map pin and detail panel", () => {
    vi.mocked(L.divIcon).mockClear();
    render(<HQNetworkMap locations={locations} labels={labels} />);

    const iconHtmls = vi
      .mocked(L.divIcon)
      .mock.calls.map((call) => String((call[0] as { html?: unknown }).html ?? ""));
    const photoPins = iconHtmls.filter((html) =>
      html.includes("https://cdn.sayvors.test/malqa-profile.jpg"),
    );
    expect(photoPins).toHaveLength(1);
    expect(photoPins[0]).toContain("https://cdn.sayvors.test/malqa-profile.jpg");
    // The other branch keeps the initials pin.
    expect(iconHtmls.some((html) => html.includes(">M<") && !html.includes("<img"))).toBe(true);

    fireEvent.click(screen.getByTestId("globe"));
    const panel = screen.getByRole("region", { name: "Al Malqa" });
    expect(
      panel.querySelector('img[src="https://cdn.sayvors.test/malqa-profile.jpg"]'),
    ).not.toBeNull();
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
