"""Turn a Google Maps link or plain coordinates into a map pin.

The create wizard normally offers a draggable map, but that needs the Maps
JavaScript key. This module backs the no-key fallback: a tenant can paste a
Google Maps share link or type coordinates, and the API returns lat/lng for
the create payload.

Short share links (``maps.app.goo.gl``) do not contain coordinates, so they
need one network hop. That hop goes through the SSRF-pinned fetcher and is
restricted to an exact Google-host allowlist. Long links and plain coordinates
are parsed locally with no network call.
"""
from __future__ import annotations

import math
import re
from urllib.parse import unquote, urlparse

from ...core.http import UnsafeUrlError
from ...core.pinned_http import fetch_pinned_final_url

# Exact hosts a short link may start on or redirect to. Country domains are
# deliberately excluded: a link that lands elsewhere must be pasted as its
# full URL (or as coordinates) so the server never needs to follow it.
MAPS_HOSTS = frozenset({
    "maps.app.goo.gl",
    "goo.gl",
    "www.google.com",
    "google.com",
    "maps.google.com",
})
SHORT_LINK_HOSTS = frozenset({"maps.app.goo.gl", "goo.gl"})

_COORD = r"(-?\d{1,3}(?:\.\d+)?)"
_PLAIN = re.compile(rf"^\s*\(?\s*{_COORD}\s*[, ]\s*\+?{_COORD}\s*\)?\s*$")
# !3d/!4d is the actual place; @ is the viewport centre. Prefer the place.
_PLACE_DATA = re.compile(rf"!3d{_COORD}!4d{_COORD}")
_AT = re.compile(rf"@{_COORD},{_COORD}")
_QUERY = re.compile(
    rf"[?&](?:q|query|ll|center|destination|origin)={_COORD}"
    rf"(?:,|%2C)\+?{_COORD}"
)
_PATH = re.compile(
    rf"/(?:search|place|dir)/[^/]*?{_COORD},\s*\+?{_COORD}"
)


def _pair(lat_text: str, lng_text: str) -> tuple[float, float] | None:
    try:
        lat = float(lat_text)
        lng = float(lng_text)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(lat) and math.isfinite(lng)):
        return None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0):
        return None
    return lat, lng


def parse_maps_coordinates(value: str) -> tuple[float, float] | None:
    """Extract the first valid lat/lng pair from a link or coordinate string."""
    text = unquote((value or "").strip())
    if not text:
        return None
    for pattern in (_PLACE_DATA, _AT, _QUERY, _PATH, _PLAIN):
        match = pattern.search(text)
        if match:
            coords = _pair(match.group(1), match.group(2))
            if coords is not None:
                return coords
    return None


def resolve_map_pin(value: str) -> tuple[float, float, str]:
    """Resolve user input to ``(latitude, longitude, source)``.

    ``source`` is ``coordinates``, ``url`` or ``short_link``. Raises ValueError
    with a tenant-safe message when the input is not a usable Google Maps pin.
    """
    text = (value or "").strip()
    if not text:
        raise ValueError("Paste a Google Maps link or coordinates.")

    if not text.lower().startswith(("http://", "https://")):
        coords = parse_maps_coordinates(text)
        if coords is None:
            raise ValueError(
                "Paste a Google Maps link or coordinates like 24.7136, 46.6753."
            )
        return coords[0], coords[1], "coordinates"

    parsed = urlparse(text)
    host = (parsed.hostname or "").strip().rstrip(".").lower()
    if host in SHORT_LINK_HOSTS:
        try:
            final_url = fetch_pinned_final_url(
                text, allowed_hosts=MAPS_HOSTS, timeout=5.0
            )
        except (UnsafeUrlError, ValueError) as exc:
            raise ValueError(
                "That Google Maps link could not be resolved. Open it in "
                "Google Maps and paste the full URL or the coordinates."
            ) from exc
        coords = parse_maps_coordinates(final_url)
        if coords is None:
            raise ValueError(
                "That link did not contain a location. Open it in Google Maps "
                "and paste the full URL or the coordinates."
            )
        return coords[0], coords[1], "short_link"

    if host not in MAPS_HOSTS:
        raise ValueError(
            "Only Google Maps links are supported. Paste the coordinates instead."
        )

    coords = parse_maps_coordinates(text)
    if coords is None:
        raise ValueError(
            "That Google Maps link did not contain coordinates. Paste the "
            "coordinates instead."
        )
    return coords[0], coords[1], "url"
