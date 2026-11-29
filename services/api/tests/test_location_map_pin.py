"""Map-pin fallback: parse links/coordinates and resolve short links safely."""
import pytest

from app.core.http import UnsafeUrlError
from app.modules.locations import map_links

SHORT_URL = "https://maps.app.goo.gl/EwQvRzxSnmRJTka59"
RESOLVED = "https://www.google.com/maps/search/24.731090,+46.711342?entry=tts"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("24.731090, 46.711342", (24.731090, 46.711342)),
        ("(24.731090, 46.711342)", (24.731090, 46.711342)),
        (
            "https://www.google.com/maps/@24.7136,46.6753,15z",
            (24.7136, 46.6753),
        ),
        (
            "https://www.google.com/maps/place/X/@24.7136,46.6753,17z/"
            "data=!3d24.731090!4d46.711342",
            (24.731090, 46.711342),
        ),
        (
            "https://maps.google.com/?q=24.73109,46.711342",
            (24.73109, 46.711342),
        ),
        (
            "https://www.google.com/maps/search/24.731090,+46.711342?entry=tts",
            (24.731090, 46.711342),
        ),
        (
            "https://www.google.com/maps/search/?api=1&query=24.73109%2C46.711342",
            (24.73109, 46.711342),
        ),
    ],
)
def test_parse_maps_coordinates(value, expected):
    assert map_links.parse_maps_coordinates(value) == pytest.approx(expected)


@pytest.mark.parametrize(
    "value",
    [
        "",
        "not a link",
        "91, 46",
        "24.7, 181",
        "https://www.google.com/maps/place/OnlyAName",
    ],
)
def test_parse_maps_coordinates_rejects_invalid(value):
    assert map_links.parse_maps_coordinates(value) is None


def test_resolve_plain_coordinates():
    assert map_links.resolve_map_pin("24.73109, 46.711342") == (
        24.73109,
        46.711342,
        "coordinates",
    )


def test_resolve_long_url_never_uses_network(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("long URLs must not trigger a network fetch")

    monkeypatch.setattr(map_links, "fetch_pinned_final_url", boom)
    lat, lng, source = map_links.resolve_map_pin(
        "https://www.google.com/maps/@24.7136,46.6753,15z"
    )
    assert (lat, lng) == pytest.approx((24.7136, 46.6753))
    assert source == "url"


def test_resolve_short_link(monkeypatch):
    seen: dict = {}

    def fake(url, *, allowed_hosts, timeout):
        seen["url"] = url
        seen["hosts"] = allowed_hosts
        seen["timeout"] = timeout
        return RESOLVED

    monkeypatch.setattr(map_links, "fetch_pinned_final_url", fake)
    lat, lng, source = map_links.resolve_map_pin(SHORT_URL)

    assert (lat, lng) == pytest.approx((24.731090, 46.711342))
    assert source == "short_link"
    assert seen["url"] == SHORT_URL
    assert "maps.app.goo.gl" in seen["hosts"]
    assert "www.google.com" in seen["hosts"]
    assert seen["timeout"] <= 5.0


def test_resolve_rejects_non_google_host():
    with pytest.raises(ValueError, match="Only Google Maps"):
        map_links.resolve_map_pin("https://example.com/maps/@24.7,46.7")


def test_resolve_short_link_rejects_unsafe_redirect(monkeypatch):
    def fake(*args, **kwargs):
        raise UnsafeUrlError("host 'evil.test' is not an allowed maps host")

    monkeypatch.setattr(map_links, "fetch_pinned_final_url", fake)
    with pytest.raises(ValueError, match="could not be resolved"):
        map_links.resolve_map_pin(SHORT_URL)


def test_resolve_short_link_rejects_missing_coordinates(monkeypatch):
    monkeypatch.setattr(
        map_links, "fetch_pinned_final_url", lambda *a, **k: "https://www.google.com/maps"
    )
    with pytest.raises(ValueError, match="did not contain a location"):
        map_links.resolve_map_pin(SHORT_URL)


@pytest.mark.asyncio
async def test_map_pin_endpoint_accepts_coordinates(client):
    resp = client.post(
        "/api/v1/locations/map-pin",
        json={"value": "24.731090, 46.711342"},
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["latitude"] == pytest.approx(24.731090)
    assert body["longitude"] == pytest.approx(46.711342)
    assert body["source"] == "coordinates"


@pytest.mark.asyncio
async def test_map_pin_endpoint_resolves_short_link(client, monkeypatch):
    monkeypatch.setattr(
        map_links, "fetch_pinned_final_url", lambda *a, **k: RESOLVED
    )
    resp = client.post(
        "/api/v1/locations/map-pin",
        json={"value": SHORT_URL},
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["source"] == "short_link"
    assert body["latitude"] == pytest.approx(24.731090)


@pytest.mark.asyncio
async def test_map_pin_endpoint_rejects_non_google_url(client):
    resp = client.post(
        "/api/v1/locations/map-pin",
        json={"value": "https://example.com/maps/@24.7,46.7"},
    )

    assert resp.status_code == 400
    assert "Only Google Maps" in resp.json()["detail"]
