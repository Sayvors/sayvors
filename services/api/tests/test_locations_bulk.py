"""Bulk CSV location edits — attributes validation, previous diff and warnings."""
import csv
import io
import json

import pytest

from app.modules.channels.models import Channel
from app.modules.channels.service import encrypt_token
from app.modules.locations import bulk
from app.modules.locations import service as locations

pytestmark = pytest.mark.asyncio


async def _bulk_connection(db, user_id):
    db.add(Channel(
        id="ch-bulk-1",
        user_id=user_id,
        platform="google_reviews",
        platform_user_id="loc-1",
        listing_key="loc-1",
        display_name="Bulk Branch",
        status="active",
        access_token=encrypt_token("at"),
        refresh_token=encrypt_token("rt"),
        metadata_json=json.dumps({
            "location_id": "loc-1",
            "attributes": {"wi_fi": "free_wi_fi"},
        }),
    ))
    await db.commit()


def _csv(row: dict) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(row))
    writer.writeheader()
    writer.writerow(row)
    return buf.getvalue()


async def test_bulk_csv_attributes_diff_against_snapshot_then_local(
    monkeypatch, db, user_id
):
    await _bulk_connection(db, user_id)
    calls: list[dict] = []

    async def _fake_push(channel, **kw):
        calls.append(kw)
        return ["attributes"], {}

    monkeypatch.setattr(locations, "_push_profile_native", _fake_push)

    first = await bulk.apply_bulk_csv(
        db, user_id, _csv({
            "listing_id": "loc-1",
            "attributes": json.dumps({"wi_fi": "paid_wi_fi"}),
        })
    )
    assert first["failed"] == 0
    assert first["success"] == 1
    assert first["warned"] == 0
    assert calls[-1]["attributes"] == {"wi_fi": "paid_wi_fi"}
    assert calls[-1]["attributes_previous"] == {"wi_fi": "free_wi_fi"}

    second = await bulk.apply_bulk_csv(
        db, user_id, _csv({
            "listing_id": "loc-1",
            "attributes": json.dumps({"free wifi": "yes"}),
        })
    )
    assert second["failed"] == 0
    assert calls[-1]["attributes"] == {"free wifi": "yes"}
    assert calls[-1]["attributes_previous"] == {"wi_fi": "paid_wi_fi"}

    profile = await locations.get_profile(db, user_id, "loc-1")
    assert profile["attributes"] == {"free wifi": "yes"}
    template = await bulk.build_template_data(db, user_id)
    assert template[0]["attributes"] == {"free wifi": "yes"}


async def test_bulk_csv_reports_google_attribute_warnings(monkeypatch, db, user_id):
    await _bulk_connection(db, user_id)

    async def _fake_push(channel, **kw):
        return [], {"attributes.unsupported": "not supported for this location: wi_fi"}

    monkeypatch.setattr(locations, "_push_profile_native", _fake_push)
    report = await bulk.apply_bulk_csv(
        db, user_id, _csv({
            "listing_id": "loc-1",
            "attributes": json.dumps({"wi_fi": "free_wi_fi"}),
        })
    )
    assert report["failed"] == 0
    assert report["success"] == 1
    assert report["warned"] == 1
    row = report["results"][0]
    assert row["status"] == "warning"
    assert "attributes.unsupported" in row["warning"]


async def test_bulk_csv_rejects_non_object_attributes(db, user_id):
    await _bulk_connection(db, user_id)
    report = await bulk.apply_bulk_csv(
        db, user_id, _csv({"listing_id": "loc-1", "attributes": '["wi_fi"]'})
    )
    assert report["failed"] == 1
    assert "JSON object" in report["results"][0]["error"]
