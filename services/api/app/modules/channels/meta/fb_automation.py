"""Facebook comment Autopilot: the shared executor with Facebook's settings.

The triage rules, the pure gate, the atomic claim, the daily cap and the
reply/hide storage are the same code Instagram uses (``ig_automation``); only
the settings table and the Graph adapter differ. Keeping one executor means a
fix to the claim or the cap applies to both networks.
"""
from __future__ import annotations

from ..models import FacebookAutomationSettings
from . import ig_automation


async def get_settings(db, channel_id: str):
    return await ig_automation.get_settings(db, channel_id, FacebookAutomationSettings)


async def get_or_create_settings(db, channel_id: str):
    return await ig_automation.get_or_create_settings(
        db, channel_id, FacebookAutomationSettings
    )


def settings_out(row, channel_id: str) -> dict:
    return ig_automation.settings_out(row, channel_id)


async def automate(db, channel, comment) -> None:
    """Decide and (unless dry-run) reply/hide for one FB comment, at most once."""
    await ig_automation.automate(
        db,
        channel,
        comment,
        settings_model=FacebookAutomationSettings,
        platform="facebook",
    )
