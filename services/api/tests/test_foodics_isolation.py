"""F7 Sentinel - Foodics is isolated: absent, failing or foreign changes nothing.

The promise this pins: a tenant without Foodics (or with a broken Foodics
connection) gets exactly the reply context it had before, and no Foodics
failure ever reaches the customer's reply.
"""
import pytest

from app.modules.assistant.reply_context import (
    GUEST,
    IDENTITY,
    ORDERS,
    build_reply_context,
)

pytestmark = pytest.mark.asyncio


@pytest.fixture
def _identity(monkeypatch):
    from app.modules.profile import business_profile

    async def _block(tenant_id, db):
        return "IDENTITY-MARK"

    monkeypatch.setattr(business_profile, "prompt_block", _block)


async def test_without_foodics_the_reply_context_is_unchanged(db, _identity):
    ctx = await build_reply_context(
        db, tenant_id="tenant-no-pos", surface="whatsapp",
        query="where is my order?", contact="966500000000",
    )

    # The Foodics sources contribute nothing...
    assert ORDERS not in ctx.sizes
    assert GUEST not in ctx.sizes
    # ...and the rest of the context is intact.
    assert IDENTITY in ctx.sizes
    assert "IDENTITY-MARK" in ctx.render()


async def test_a_broken_foodics_never_breaks_the_reply(db, _identity, monkeypatch):
    from app.modules.integrations.foodics import context as foodics_context

    async def _boom(*args, **kwargs):
        raise RuntimeError("foodics down")

    # The sources guard themselves, but even a raised error must not escape
    # build_reply_context: a POS outage is never a reply outage.
    monkeypatch.setattr(foodics_context, "orders_block", _boom)
    monkeypatch.setattr(foodics_context, "customer_block", _boom)

    ctx = await build_reply_context(
        db, tenant_id="tenant-no-pos", surface="whatsapp",
        query="hi", contact="966500000000",
    )

    assert IDENTITY in ctx.sizes
    assert ORDERS not in ctx.sizes
    assert GUEST not in ctx.sizes


async def test_the_webhook_is_closed_without_a_secret(client, db):
    from app.modules.integrations.foodics.models import FoodicsWebhookEvent

    # Whatever the configured secret, a request without it is refused and
    # nothing is written.
    res = client.post(
        "/api/v1/integrations/foodics/webhook",
        content=b'{"event": "order.created"}',
    )
    assert res.status_code == 403
    assert (await db.execute(FoodicsWebhookEvent.__table__.select())).first() is None
