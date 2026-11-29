"""Live business counts use distinct users, never channel-row arithmetic."""
from app.modules.admin.stats import get_live_stats
from app.modules.channels.models import Channel


def _channel(user_id, status, key):
    return Channel(
        id=f"ch-{key}", user_id=user_id, platform="google_reviews",
        platform_user_id=f"pu-{key}", listing_key=f"loc-{key}", status=status,
    )


async def test_live_business_counts_are_per_user_not_per_channel(db):
    db.add_all([
        # One tenant with two healthy locations and one expired location.
        _channel("tenant-a", "active", "1"),
        _channel("tenant-a", "active", "2"),
        _channel("tenant-a", "expired", "3"),
        # A tenant whose every Google channel is disconnected.
        _channel("tenant-b", "disconnected", "4"),
    ])
    await db.commit()

    stats = await get_live_stats(db)

    assert stats["businesses_connected"] == 1
    assert stats["businesses_disconnected"] == 1
