"""Inbox thread routes are tenant-owned, not just role-checked.

2026-12-08 audit H-2/H-3: ``channel_level`` returns "edit" for an owner on any
channel id, so a foreign id passed the check and read/mutated another tenant's
thread. The delete route was already guarded; these cover the five others.
"""
import pytest

from app.modules.channels.models import Channel

OWN = "own-channel-0000-0000-0000-000000000001"
FOREIGN = "foreign-channel-000-0000-0000-000000000002"


async def _seed(db, user_id, other_user_id):
    db.add(Channel(
        id=OWN, user_id=user_id, platform="whatsapp",
        platform_user_id="own-phone", display_name="Mine", status="active",
    ))
    db.add(Channel(
        id=FOREIGN, user_id=other_user_id, platform="whatsapp",
        platform_user_id="foreign-phone", display_name="Theirs", status="active",
    ))
    await db.commit()


CALLS = [
    ("GET", f"/api/v1/inbox/threads/{FOREIGN}/966500000000", None),
    ("POST", f"/api/v1/inbox/threads/{FOREIGN}/966500000000/read", None),
    ("PATCH", f"/api/v1/inbox/threads/{FOREIGN}/966500000000/archive", {}),
    ("PATCH", f"/api/v1/inbox/threads/{FOREIGN}/966500000000/pin", {}),
    (
        "PATCH",
        f"/api/v1/inbox/threads/{FOREIGN}/966500000000/category",
        {"category": "inquiry", "priority": "normal"},
    ),
    ("DELETE", f"/api/v1/inbox/threads/{FOREIGN}/966500000000", None),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("method,path,body", CALLS)
async def test_a_foreign_channel_id_is_404(
    client, db, user_id, other_user_id, method, path, body
):
    await _seed(db, user_id, other_user_id)

    res = client.request(method, path, json=body)

    assert res.status_code == 404, (method, path, res.text)


@pytest.mark.asyncio
@pytest.mark.parametrize("method,path", [
    ("GET", f"/api/v1/inbox/threads/{OWN}/966500000000"),
    ("POST", f"/api/v1/inbox/threads/{OWN}/966500000000/read"),
])
async def test_the_tenant_s_own_channel_still_works(client, db, user_id, other_user_id, method, path):
    await _seed(db, user_id, other_user_id)

    res = client.request(method, path)

    assert res.status_code == 200, (method, path, res.text)
