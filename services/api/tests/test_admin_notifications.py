"""Admin notifications: identical info events collapse instead of burying alerts."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.modules.admin import service
from app.modules.admin.models import AdminNotification


async def _count(db):
    return len((await db.execute(select(AdminNotification))).scalars().all())


async def test_identical_info_notifications_are_deduplicated(db):
    for _ in range(4):
        await service.create_admin_notification(
            db, kind="request", title="New plan request",
            body="test@example.com requested plan (pro)", href="/requests",
        )

    assert await _count(db) == 1


async def test_warnings_are_never_deduplicated(db):
    for _ in range(3):
        await service.create_admin_notification(
            db, kind="system", severity="warn", title="Provider degraded",
            body="openrouter timeouts", href="/logs",
        )

    assert await _count(db) == 3


async def test_cleanup_keeps_only_the_newest_duplicate(db):
    now = datetime.now(timezone.utc)
    for i in range(5):
        db.add(AdminNotification(
            id=f"dup-{i}", kind="request", severity="info",
            title="New plan request", body="same body", href="/requests",
            created_at=now - timedelta(minutes=i),
        ))
    await db.commit()

    removed = await service.deduplicate_admin_notifications(db, "")

    assert removed == 4
    remaining = (await db.execute(select(AdminNotification))).scalars().all()
    assert len(remaining) == 1
    assert remaining[0].id == "dup-0"


async def test_cleanup_is_idempotent(db):
    now = datetime.now(timezone.utc)
    db.add(AdminNotification(
        id="one", kind="request", title="New plan request",
        body="same", created_at=now,
    ))
    await db.commit()

    assert await service.deduplicate_admin_notifications(db, "") == 0
    assert await service.deduplicate_admin_notifications(db, "") == 0
    assert await _count(db) == 1
