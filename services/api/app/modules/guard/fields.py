"""Pure extraction, diff and restore mapping for Sayvors Guard snapshots.

Keeping this module free of database/HTTP dependencies makes the
security-sensitive part (what counts as a change, what may be restored) easy
to unit test and audit.
"""
from __future__ import annotations

import json
from typing import Any

from ..channels.google_business import (
    google_periods_to_hours,
    google_special_hours_to_entries,
)
from ..channels.google_reviews import (
    location_categories,
    location_coordinates,
    location_hours,
    location_service_area,
)

# (key, human label) in stable display/diff order. Includes 20+ GBP fields.
FIELD_SPECS: tuple[tuple[str, str], ...] = (
    ("title", "Business name"),
    ("store_code", "Store code"),
    ("phone_primary", "Primary phone"),
    ("phone_additional", "Additional phones"),
    ("website", "Website"),
    ("description", "Description"),
    ("primary_category", "Primary category"),
    ("additional_categories", "Additional categories"),
    ("address_lines", "Address lines"),
    ("locality", "City"),
    ("administrative_area", "Region"),
    ("postal_code", "Postal code"),
    ("region_code", "Country/region code"),
    ("regular_hours", "Regular hours"),
    ("special_hours", "Special hours"),
    ("more_hours", "Additional hours"),
    ("service_area", "Service area"),
    ("attributes", "Attributes"),
    ("opening_date", "Opening date"),
    ("open_status", "Open status"),
    ("can_reopen", "Can reopen"),
    ("latitude", "Latitude"),
    ("longitude", "Longitude"),
    ("place_id", "Place ID"),
    ("maps_url", "Maps URL"),
    ("new_review_url", "New review link"),
    ("labels", "Labels"),
    ("services", "Services"),
)

FIELD_LABELS: dict[str, str] = dict(FIELD_SPECS)

# Fields that can be written back through the existing Locations/GBP write
# pipeline (locations.service.update_profile). Read-only/Google-only fields
# still alert and appear in history, but a restore request refuses them.
RESTORABLE_FIELDS: frozenset[str] = frozenset(
    {
        "title",
        "phone_primary",
        "website",
        "description",
        "primary_category",
        "additional_categories",
        "address_lines",
        "locality",
        "administrative_area",
        "postal_code",
        "region_code",
        "regular_hours",
        "special_hours",
        "more_hours",
        "service_area",
        "attributes",
        "opening_date",
        "open_status",
        "labels",
        "services",
    }
)

# Field key -> section name reported by GoogleBusinessClient.push_profile.
RESTORE_SECTION: dict[str, str] = {
    "title": "name",
    "phone_primary": "phone",
    "website": "website",
    "description": "description",
    "primary_category": "categories",
    "additional_categories": "categories",
    "address_lines": "address",
    "locality": "address",
    "administrative_area": "address",
    "postal_code": "address",
    "region_code": "address",
    "regular_hours": "hours.regular",
    "special_hours": "hours.special",
    "more_hours": "hours.more",
    "service_area": "service_area",
    "attributes": "attributes",
    "opening_date": "opening_date",
    "open_status": "open_status",
    "labels": "labels",
    "services": "services",
}

ADDRESS_FIELDS = (
    "address_lines",
    "locality",
    "administrative_area",
    "postal_code",
    "region_code",
)

_OPEN_STATUSES = frozenset(
    {"OPEN", "CLOSED_TEMPORARILY", "CLOSED_PERMANENTLY"}
)

_TEXT_FIELDS = (
    "title",
    "store_code",
    "phone_primary",
    "website",
    "description",
    "primary_category",
    "locality",
    "administrative_area",
    "postal_code",
    "region_code",
    "open_status",
    "place_id",
    "maps_url",
    "new_review_url",
)


def _text(value: Any) -> str:
    return str(value).strip() if value not in (None, "") else ""


def _strings(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    out: list[str] = []
    for item in value:
        text = _text(item)
        if text and text not in out:
            out.append(text)
    return out


def _service_labels(items: Any) -> list[str]:
    labels: list[str] = []
    for item in items if isinstance(items, list) else []:
        name = ""
        if isinstance(item, dict):
            free = item.get("freeFormServiceItem")
            label = free.get("label") if isinstance(free, dict) else None
            if isinstance(label, dict):
                name = _text(label.get("displayName"))
            if not name:
                structured = item.get("structuredServiceItem")
                if isinstance(structured, dict):
                    name = _text(
                        structured.get("serviceTypeId")
                        or structured.get("description")
                    )
            if not name:
                name = _text(item.get("displayName") or item.get("name"))
        else:
            name = _text(item)
        if name and name not in labels:
            labels.append(name)
    return sorted(labels)


def _opening_date(loc: dict) -> str:
    opening = ((loc.get("openInfo") or {}).get("openingDate") or {})
    if not isinstance(opening, dict):
        return ""
    try:
        year, month, day = (
            int(opening.get("year") or 0),
            int(opening.get("month") or 0),
            int(opening.get("day") or 0),
        )
    except (TypeError, ValueError):
        return ""
    if year and month and day:
        return f"{year:04d}-{month:02d}-{day:02d}"
    return ""


def _attributes_map(attributes: dict[str, Any] | None) -> dict[str, str]:
    if not isinstance(attributes, dict):
        return {}
    return {
        str(key).strip(): str(value).strip()
        for key, value in sorted(attributes.items(), key=lambda item: str(item[0]))
        if str(key).strip() and value not in (None, "")
    }


def extract_fields(
    loc: dict,
    *,
    attributes: dict[str, Any] | None = None,
    services: list[dict] | None = None,
) -> dict[str, Any]:
    """Build the canonical field map for one live Google Location response.

    ``attributes=None`` or ``services=None`` means that source could not be
    read (or was not requested) and the key is omitted so a transient read
    failure is NEVER stored as "the field was cleared".
    """
    loc = loc if isinstance(loc, dict) else {}
    address = loc.get("storefrontAddress") or {}
    if not isinstance(address, dict):
        address = {}
    phones = loc.get("phoneNumbers") or {}
    if not isinstance(phones, dict):
        phones = {}
    categories = location_categories(loc)
    coords = location_coordinates(loc)
    meta = loc.get("metadata") or {}
    if not isinstance(meta, dict):
        meta = {}
    profile = loc.get("profile") or {}
    if not isinstance(profile, dict):
        profile = {}
    open_info = loc.get("openInfo") or {}
    if not isinstance(open_info, dict):
        open_info = {}

    fields: dict[str, Any] = {
        "title": _text(loc.get("title")),
        "store_code": _text(loc.get("storeCode")),
        "phone_primary": _text(phones.get("primaryPhone")),
        "phone_additional": _strings(phones.get("additionalPhones")),
        "website": _text(loc.get("websiteUri")),
        "description": _text(profile.get("description")),
        "primary_category": _text(categories.get("primary")),
        "additional_categories": list(categories.get("additional") or []),
        "address_lines": _strings(address.get("addressLines")),
        "locality": _text(address.get("locality")),
        "administrative_area": _text(address.get("administrativeArea")),
        "postal_code": _text(address.get("postalCode")),
        "region_code": _text(address.get("regionCode")).upper(),
        "regular_hours": google_periods_to_hours(
            (loc.get("regularHours") or {}).get("periods")
        ),
        "special_hours": google_special_hours_to_entries(
            (loc.get("specialHours") or {}).get("specialHourPeriods")
        ),
        "more_hours": list(location_hours(loc).get("more") or []),
        "service_area": location_service_area(loc),
        "opening_date": _opening_date(loc),
        "open_status": _text(open_info.get("status")),
        "can_reopen": bool(open_info.get("canReopen")),
        "latitude": coords[0],
        "longitude": coords[1],
        "place_id": _text(meta.get("placeId")),
        "maps_url": _text(meta.get("mapsUri") or meta.get("mapsUrl")),
        "new_review_url": _text(meta.get("newReviewUrl")),
        "labels": sorted(_strings(loc.get("labels"))),
    }
    if attributes is not None:
        fields["attributes"] = _attributes_map(attributes)
    raw_services = services if services is not None else loc.get("serviceItems")
    if raw_services is not None:
        fields["services"] = _service_labels(raw_services)
    # Keep only the declared canonical keys, in stable order.
    return {key: fields[key] for key, _label in FIELD_SPECS if key in fields}


def canonical(value: Any) -> str:
    """Stable JSON representation used for equality checks."""
    try:
        return json.dumps(
            value, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        )
    except TypeError:
        return json.dumps(str(value), ensure_ascii=False)


def values_equal(left: Any, right: Any) -> bool:
    return canonical(left) == canonical(right)


def diff_fields(
    old_fields: dict[str, Any], new_fields: dict[str, Any]
) -> list[dict[str, Any]]:
    """Field-level differences, skipping keys absent from either side.

    Missing keys happen when a source (attributes/services) failed to load or
    after a deploy introduces a new tracked field; neither should produce a
    false "field cleared" alert.
    """
    old_fields = old_fields if isinstance(old_fields, dict) else {}
    new_fields = new_fields if isinstance(new_fields, dict) else {}
    changes: list[dict[str, Any]] = []
    for key, label in FIELD_SPECS:
        if key not in old_fields or key not in new_fields:
            continue
        old_value, new_value = old_fields[key], new_fields[key]
        if values_equal(old_value, new_value):
            continue
        changes.append(
            {
                "field": key,
                "label": label,
                "old_value": old_value,
                "new_value": new_value,
            }
        )
    return changes


def change_restorable(field: str, old_value: Any) -> bool:
    """Whether the previous value can be restored through existing writers."""
    if field not in RESTORABLE_FIELDS:
        return False
    if field in {
        "title",
        "phone_primary",
        "website",
        "description",
        "primary_category",
        "opening_date",
    }:
        return isinstance(old_value, str) and bool(old_value.strip())
    if field == "additional_categories":
        return isinstance(old_value, list) and all(
            isinstance(item, str) for item in old_value
        )
    if field == "regular_hours":
        return isinstance(old_value, dict) and bool(old_value)
    if field in {"special_hours", "more_hours"}:
        return isinstance(old_value, list)
    if field == "service_area":
        return (
            isinstance(old_value, list)
            and bool(old_value)
            and all(isinstance(item, str) and item.strip() for item in old_value)
        )
    if field == "attributes":
        return isinstance(old_value, dict) and all(
            isinstance(key, str) and isinstance(value, str)
            for key, value in old_value.items()
        )
    if field == "address_lines":
        return (
            isinstance(old_value, list)
            and bool(old_value)
            and all(isinstance(item, str) and item.strip() for item in old_value)
        )
    if field in {"locality", "administrative_area", "postal_code", "region_code"}:
        return isinstance(old_value, str) and bool(old_value.strip())
    if field == "open_status":
        return (
            isinstance(old_value, str)
            and old_value.strip().upper() in _OPEN_STATUSES
        )
    if field in {"labels", "services"}:
        return isinstance(old_value, list) and all(
            isinstance(item, str) and item.strip() for item in old_value
        )
    return False


def build_storefront_address(
    old_address_fields: dict[str, Any], live_snapshot: dict[str, Any]
) -> dict[str, Any] | None:
    """Combine restored address fields with the current snapshot into a
    complete Google ``storefrontAddress`` object.

    Google rejects partial address patches, so restoring one component changes
    only that component while keeping the other live values.
    """
    snapshot = live_snapshot if isinstance(live_snapshot, dict) else {}
    merged = {
        key: (
            old_address_fields[key]
            if key in old_address_fields
            else snapshot.get(key)
        )
        for key in ADDRESS_FIELDS
    }
    lines = merged.get("address_lines")
    if not isinstance(lines, list):
        lines = [lines] if isinstance(lines, str) else []
    lines = [str(line).strip() for line in lines if str(line).strip()][:5]
    locality = str(merged.get("locality") or "").strip()
    region_code = str(merged.get("region_code") or "").strip().upper()[:2]
    if not lines or not locality or not region_code:
        return None
    address: dict[str, Any] = {
        "regionCode": region_code,
        "languageCode": "en",
        "locality": locality[:255],
        "addressLines": [line[:255] for line in lines],
    }
    administrative_area = str(merged.get("administrative_area") or "").strip()
    if administrative_area:
        address["administrativeArea"] = administrative_area[:255]
    postal_code = str(merged.get("postal_code") or "").strip()
    if postal_code:
        address["postalCode"] = postal_code[:32]
    return address


def restore_update_kwargs(fields: dict[str, Any]) -> dict[str, Any]:
    """Translate approved guard fields into locations.service.update_profile args.

    Raises ``ValueError`` on any non-restorable field or unusable value so the
    executor fails closed instead of partially writing unexpected data.
    """
    if not isinstance(fields, dict) or not fields:
        raise ValueError("No restorable fields supplied.")
    unknown = sorted(set(fields) - RESTORABLE_FIELDS)
    if unknown:
        raise ValueError(
            "Fields cannot be restored automatically: " + ", ".join(unknown)
        )
    for field, value in fields.items():
        if not change_restorable(field, value):
            raise ValueError(f"Previous value for '{field}' cannot be restored.")

    kwargs: dict[str, Any] = {}
    if "title" in fields:
        kwargs["name"] = str(fields["title"]).strip()[:255]
    if "phone_primary" in fields:
        kwargs["phone"] = str(fields["phone_primary"]).strip()[:40]
    if "website" in fields:
        kwargs["website"] = str(fields["website"]).strip()[:255]
    if "description" in fields:
        kwargs["description"] = str(fields["description"])[:750]
    if "opening_date" in fields:
        kwargs["opening_date"] = str(fields["opening_date"])
    if "service_area" in fields:
        kwargs["service_area"] = list(fields["service_area"])
    if "attributes" in fields:
        kwargs["attributes"] = {
            str(key)[:120]: str(value)[:500]
            for key, value in dict(fields["attributes"]).items()
        }
    if "primary_category" in fields or "additional_categories" in fields:
        categories: dict[str, Any] = {}
        if "primary_category" in fields:
            categories["primary"] = str(fields["primary_category"]).strip()[:255]
        if "additional_categories" in fields:
            categories["additional"] = [
                str(item)[:255] for item in list(fields["additional_categories"])
            ][:50]
        kwargs["categories"] = categories
    if any(key in fields for key in ("regular_hours", "special_hours", "more_hours")):
        hours: dict[str, Any] = {}
        if "regular_hours" in fields:
            hours["regular"] = dict(fields["regular_hours"])
        if "special_hours" in fields:
            hours["special"] = list(fields["special_hours"])[:100]
        if "more_hours" in fields:
            hours["more"] = list(fields["more_hours"])[:100]
        kwargs["hours"] = hours
    if any(key in fields for key in ADDRESS_FIELDS):
        kwargs["address_fields"] = {
            key: fields[key] for key in ADDRESS_FIELDS if key in fields
        }
    if "open_status" in fields:
        kwargs["open_status"] = str(fields["open_status"]).strip().upper()
    if "labels" in fields:
        kwargs["labels"] = [
            str(item).strip()[:255] for item in list(fields["labels"]) if str(item).strip()
        ][:100]
    if "services" in fields:
        kwargs["services"] = [
            str(item).strip()[:140]
            for item in list(fields["services"])
            if str(item).strip()
        ][:100]
    return kwargs


def value_preview(value: Any, *, limit: int = 160) -> str:
    """Compact human-readable preview for alerts, approvals and MCP output."""
    if value is None or value == "" or value == [] or value == {}:
        return "(empty)"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, list):
        if all(isinstance(item, str) for item in value):
            text = ", ".join(value)
        elif all(isinstance(item, dict) and "date" in item for item in value):
            parts = []
            for item in value:
                hours = "Closed" if str(item.get("hours") or "").lower().find("closed") >= 0 else item.get("hours")
                parts.append(f"{item.get('date')}: {hours}")
            text = "; ".join(parts)
        else:
            text = canonical(value)
    elif isinstance(value, dict):
        if any(key in value for key in ("open", "close", "closed")) and set(value) <= {
            "open", "close", "closed", "all_day"
        }:
            text = "Closed" if value.get("closed") else f"{value.get('open') or '?'}–{value.get('close') or '?'}"
        elif all(
            isinstance(item, dict) and set(item) <= {"open", "close", "closed", "all_day"}
            for item in value.values()
        ):
            parts = []
            for day, cfg in value.items():
                if isinstance(cfg, dict):
                    if cfg.get("closed"):
                        parts.append(f"{day}: closed")
                    elif cfg.get("all_day"):
                        parts.append(f"{day}: 24h")
                    else:
                        parts.append(f"{day}: {cfg.get('open')}–{cfg.get('close')}")
            text = "; ".join(parts)
        else:
            text = ", ".join(f"{k}={v}" for k, v in value.items())
    else:
        text = str(value)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"
