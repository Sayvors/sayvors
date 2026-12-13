"""MetaIntegrationService: tenant connections, assets, health.

One generic service for WhatsApp / Facebook / Instagram. Routers call this;
provider differences live in providers/*. All queries are tenant-scoped.
"""
import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from . import oauth as _oauth
from .credentials import decrypt_connection_token, encrypt_credential, sanitize_metadata
from .models import MetaAsset, MetaConnection
from ..models import Channel, ChannelMessage
from .providers.base import DiscoveredAsset, MetaAPIError, MetaProviderAdapter
from .providers.facebook import FacebookAdapter
from .providers.instagram import InstagramAdapter
from .providers.whatsapp import WhatsAppAdapter

logger = logging.getLogger(__name__)

ADAPTERS: dict[str, MetaProviderAdapter] = {
    "whatsapp": WhatsAppAdapter(),
    "facebook": FacebookAdapter(),
    "instagram": InstagramAdapter(),
}

# Asset types that become Channel rows (inbox / auto-reply UI surface).
MESSAGING_ASSETS: dict[str, str] = {
    "phone_number": "whatsapp",
    "page": "facebook",
    "ig_account": "instagram",
}


def get_adapter(provider: str) -> MetaProviderAdapter:
    try:
        return ADAPTERS[provider]
    except KeyError:
        raise ValueError(f"Unknown Meta provider: {provider}")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ── Connections ──────────────────────────────────────────


async def list_connections(db: AsyncSession, tenant_id: str) -> list[MetaConnection]:
    rows = (
        await db.execute(
            select(MetaConnection)
            .where(MetaConnection.tenant_id == tenant_id)
            .order_by(MetaConnection.created_at)
        )
    ).scalars().all()
    rows = list(rows)
    providers = {r.provider for r in rows}
    # Instagram never gets its own Login dialog — it rides the Facebook one,
    # and only the callback/discovery creates its marker row. Tenants who
    # connected before that marker existed (or mid-flow) would otherwise see
    # the IG card offering Connect forever. Synthesize; never persist here.
    # A real row in ANY state (even revoked) suppresses this.
    fb = next((r for r in rows if r.provider == "facebook"), None)
    if fb is not None and "instagram" not in providers:
        marker = MetaConnection(
            id=f"synthetic-{fb.id}",
            tenant_id=tenant_id,
            provider="instagram",
            connection_type="via_facebook",
            status=fb.status,
            scopes=list(fb.scopes or []),
            created_at=fb.created_at,
        )
        rows.append(marker)
    return rows


async def get_connection(
    db: AsyncSession, tenant_id: str, provider: str
) -> MetaConnection | None:
    return (
        await db.execute(
            select(MetaConnection).where(
                MetaConnection.tenant_id == tenant_id,
                MetaConnection.provider == provider,
            )
        )
    ).scalar_one_or_none()


async def start_connect(
    db: AsyncSession, tenant_id: str, provider: str, metadata: dict | None = None
) -> dict:
    """Create an OAuth transaction and return the provider auth entry."""
    adapter = get_adapter(provider)
    state, _txn = await _oauth.create_transaction(db, tenant_id, provider, metadata)
    try:
        entry = adapter.build_auth_entry(state)
    except MetaAPIError:
        await _oauth.fail_transaction(db, _txn.id)
        raise
    logger.info("Meta connect started provider=%s tenant=%s", provider, tenant_id)
    return {"provider": provider, **entry}


async def store_connection(
    db: AsyncSession,
    tenant_id: str,
    provider: str,
    credentials: dict,
    scopes: list[str] | None = None,
) -> MetaConnection:
    """Upsert the (tenant, provider) connection with encrypted token."""
    token = credentials.get("access_token", "")
    if provider == "whatsapp" and not token:
        raise ValueError("WhatsApp connection requires an access token")
    conn = await get_connection(db, tenant_id, provider)
    if conn is None:
        conn = MetaConnection(id=str(uuid.uuid4()), tenant_id=tenant_id, provider=provider)
    conn.connection_type = credentials.get("connection_type", "oauth")
    conn.meta_business_id = credentials.get("business_id")
    if token:
        conn.access_token_encrypted = encrypt_credential(token)
    conn.scopes = scopes or credentials.get("scopes", []) or []
    conn.status = "active"
    token_state_keys = {
        "token_kind", "token_expires_at", "data_access_expires_at",
        "token_last_rotated_at", "token_rotation_error", "token_expiry_source",
        "token_rotation_next_attempt_at",
    }
    conn.connection_metadata = sanitize_metadata({
        k: v for k, v in credentials.items()
        if k != "access_token" and not k.startswith("_") and k not in token_state_keys
    })
    if provider == "whatsapp" and (token or token_state_keys.intersection(credentials)):
        conn.token_kind = credentials.get("token_kind")
        conn.token_expires_at = credentials.get("token_expires_at")
        conn.data_access_expires_at = credentials.get("data_access_expires_at")
        conn.token_last_rotated_at = credentials.get("token_last_rotated_at")
        conn.token_rotation_attempts = 0
        conn.token_rotation_error = credentials.get("token_rotation_error")
        conn.token_rotation_next_attempt_at = credentials.get("token_rotation_next_attempt_at")
        conn.token_rotation_lease_until = None
        conn.status = credentials.get("_token_status", "active")
        if credentials.get("token_expiry_source"):
            conn.connection_metadata["token_expiry_source"] = credentials["token_expiry_source"]
    db.add(conn)
    await db.commit()
    await db.refresh(conn)
    logger.info("Meta connection stored provider=%s tenant=%s", provider, tenant_id)
    return conn


# ── Assets ───────────────────────────────────────────────


async def list_assets(
    db: AsyncSession, tenant_id: str, provider: str | None = None
) -> list[MetaAsset]:
    # Dev-seeded assets (scripts/seed_test_whatsapp_asset.py) are not
    # tenant-selectable and read as duplicate junk next to the real signup's.
    # They carry {"source": "dev_seed"} on the row itself, because their
    # connection was since replaced in place by the real one
    # ((tenant_id, provider) is unique), so the connection_type test alone no
    # longer identifies them.
    stmt = (
        select(MetaAsset)
        .join(MetaConnection, MetaAsset.connection_id == MetaConnection.id)
        .where(
            MetaAsset.tenant_id == tenant_id,
            MetaConnection.connection_type != "dev_seed",
            func.coalesce(MetaAsset.asset_metadata["source"].as_string(), "") != "dev_seed",
        )
    )
    if provider:
        stmt = stmt.where(MetaAsset.provider == provider)
    return list((await db.execute(stmt.order_by(MetaAsset.created_at))).scalars().all())


async def save_discovered_assets(
    db: AsyncSession,
    tenant_id: str,
    provider: str,
    connection: MetaConnection,
    discovered: list[DiscoveredAsset],
) -> list[MetaAsset]:
    """Upsert discovered assets (inactive until the tenant selects them)."""
    out: list[MetaAsset] = []
    # Resolve parent links by external id within this batch + DB.
    existing = {
        a.external_asset_id: a.id
        for a in await list_assets(db, tenant_id, provider)
    }
    for d in discovered:
        row = (
            await db.execute(
                select(MetaAsset).where(
                    MetaAsset.tenant_id == tenant_id,
                    MetaAsset.provider == provider,
                    MetaAsset.external_asset_id == d.external_asset_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            row = MetaAsset(
                id=str(uuid.uuid4()),
                tenant_id=tenant_id,
                connection_id=connection.id,
                provider=provider,
                asset_type=d.asset_type,
                external_asset_id=d.external_asset_id,
            )
        row.connection_id = connection.id
        row.name = d.name or row.name
        row.username = d.username or row.username
        row.phone = d.phone or row.phone
        row.asset_metadata = {**(row.asset_metadata or {}), **(d.extra or {})}
        if d.parent_external_id:
            parent_id = existing.get(d.parent_external_id)
            if parent_id is None:
                parent = (
                    await db.execute(
                        select(MetaAsset).where(
                            MetaAsset.tenant_id == tenant_id,
                            MetaAsset.external_asset_id == d.parent_external_id,
                        )
                    )
                ).scalar_one_or_none()
                parent_id = parent.id if parent else None
            row.parent_asset_id = parent_id
        db.add(row)
        await db.flush()
        existing[d.external_asset_id] = row.id
        out.append(row)
    await db.commit()
    logger.info(
        "Meta assets discovered provider=%s tenant=%s count=%d",
        provider, tenant_id, len(out),
    )
    return out


async def select_assets(
    db: AsyncSession, tenant_id: str, provider: str, asset_ids: list[str]
) -> list[MetaAsset]:
    """Replace the tenant's active asset set for one provider.

    The frontend always sends the full checked list, so assets left out of
    asset_ids were deliberately unchecked — they are deactivated here (their
    inbox threads and dashboard charts go quiet until re-selected).
    """
    from ..models import Channel

    rows = (
        await db.execute(
            select(MetaAsset).where(
                MetaAsset.tenant_id == tenant_id,
                MetaAsset.provider == provider,
                MetaAsset.id.in_(asset_ids),
            )
        )
    ).scalars().all()
    found = {a.id for a in rows}
    missing = set(asset_ids) - found
    if missing:
        raise ValueError("Unknown assets for this tenant")

    activated: list[MetaAsset] = []
    for asset in rows:
        asset.active = True
        asset.status = "connected"
        db.add(asset)
        platform = MESSAGING_ASSETS.get(asset.asset_type)
        if platform:
            label = asset.name or asset.username or asset.phone or asset.external_asset_id
            existing_channel = (
                await db.execute(
                    select(Channel).where(
                        Channel.user_id == tenant_id,
                        Channel.platform == platform,
                        Channel.platform_user_id == asset.external_asset_id,
                    )
                )
            ).scalar_one_or_none()
            if existing_channel is None:
                db.add(
                    Channel(
                        id=str(uuid.uuid4()),
                        user_id=tenant_id,
                        platform=platform,
                        platform_user_id=asset.external_asset_id,
                        display_name=label,
                        status="active",
                    )
                )
            elif existing_channel.status == "disconnected":
                # Reconnect of the same number: the channel and its history
                # come back — disconnect only ever marked it unreachable.
                existing_channel.status = "active"
                db.add(existing_channel)
        activated.append(asset)

    # Container assets — a WABA above its phone numbers, a Page above an
    # Instagram account — are not messaging channels and the UI never offers
    # them as checkboxes. They still have to stay active: template calls
    # resolve the WABA through this row, and a parent that the selection
    # sweep below deactivates breaks them silently. Activate the whole parent
    # chain of what was selected and keep it out of that sweep.
    container_ids: set[str] = set()
    pending_parents = {a.parent_asset_id for a in activated if a.parent_asset_id}
    while pending_parents:
        parent_id = pending_parents.pop()
        if parent_id in container_ids:
            continue
        parent = await db.get(MetaAsset, parent_id)
        # A parent may belong to another provider on purpose: an Instagram
        # account sends through its parent Facebook Page. Only the tenant
        # boundary matters here.
        if parent is None or parent.tenant_id != tenant_id:
            continue
        container_ids.add(parent.id)
        parent.active = True
        parent.status = "connected"
        db.add(parent)
        if parent.parent_asset_id:
            pending_parents.add(parent.parent_asset_id)

    # Deselection: same-provider active assets the tenant left unchecked go
    # inactive, and their messaging channel is marked disconnected — the same
    # semantics as a soft disconnect, so the inbox and dashboard hide the
    # asset's data while the history is kept for a re-selection. An empty
    # selection deactivates everything, including containers: the tenant has
    # unchecked every number, so no parent should linger as "connected".
    keep_ids = set(asset_ids) | container_ids
    deselected_filter = [
        MetaAsset.tenant_id == tenant_id,
        MetaAsset.provider == provider,
        MetaAsset.active.is_(True),
    ]
    if keep_ids:
        deselected_filter.append(MetaAsset.id.not_in(keep_ids))
    deselected = (
        await db.execute(select(MetaAsset).where(*deselected_filter))
    ).scalars().all()

    # An Instagram account sends through its parent Page's token, so a
    # deselected page takes its still-active IG children with it — otherwise
    # they would stay "active" while silently unable to send.
    page_ids = {a.id for a in deselected if a.asset_type == "page"}
    cascaded_igs: list[MetaAsset] = []
    if page_ids:
        cascaded_igs = list(
            (
                await db.execute(
                    select(MetaAsset).where(
                        MetaAsset.tenant_id == tenant_id,
                        MetaAsset.asset_type == "ig_account",
                        MetaAsset.active.is_(True),
                        MetaAsset.parent_asset_id.in_(page_ids),
                    )
                )
            ).scalars().all()
        )

    for asset in [*deselected, *cascaded_igs]:
        asset.active = False
        asset.status = "disconnected"
        db.add(asset)
        platform = MESSAGING_ASSETS.get(asset.asset_type)
        if platform:
            existing_channel = (
                await db.execute(
                    select(Channel).where(
                        Channel.user_id == tenant_id,
                        Channel.platform == platform,
                        Channel.platform_user_id == asset.external_asset_id,
                    )
                )
            ).scalar_one_or_none()
            if existing_channel is not None and existing_channel.status == "active":
                existing_channel.status = "disconnected"
                db.add(existing_channel)
    if deselected or cascaded_igs:
        logger.info(
            "Meta assets deselected provider=%s tenant=%s count=%d",
            provider, tenant_id, len(deselected) + len(cascaded_igs),
        )

    await db.commit()
    logger.info(
        "Meta assets selected provider=%s tenant=%s count=%d",
        provider, tenant_id, len(activated),
    )
    # Already committed: a Graph hiccup here must never roll back the
    # tenant's selection — the next select retries the subscription.
    await _subscribe_messaging_webhooks(db, activated)
    return activated


async def get_instagram_page_credentials(
    db: AsyncSession, asset: MetaAsset
) -> tuple[str, str]:
    """(page_id, page_token) for an ig_account asset's parent Page.

    IG messaging rides the parent Page's token — the IG connection only
    holds a user token. `parent_asset_id` is the only link (SET NULL when
    the Page row is deleted), hence the empty pair as the failure value.
    """
    if not asset.parent_asset_id:
        return "", ""
    page = (
        await db.execute(
            select(MetaAsset).where(MetaAsset.id == asset.parent_asset_id)
        )
    ).scalar_one_or_none()
    if page is None:
        return "", ""
    return page.external_asset_id, (page.asset_metadata or {}).get(
        "page_access_token", ""
    )


async def channel_page_token(db: AsyncSession, channel) -> str:
    """The Page token that sends for a Meta channel row, or "".

    Messenger and Instagram messaging ride the parent Facebook Page's token;
    the ``Channel`` row itself stores no Meta credential (the token lives on
    the ``MetaAsset``). Every send path - posts, stories, reels, profile and
    banner edits, deletes - must resolve it the same way, so the rule lives
    here once instead of per caller.
    """
    platform = getattr(channel, "platform", "")
    asset = (
        await db.execute(
            select(MetaAsset).where(
                MetaAsset.tenant_id == channel.user_id,
                MetaAsset.provider == platform,
                MetaAsset.external_asset_id == channel.platform_user_id,
            )
        )
    ).scalars().first()
    if asset is None:
        return ""
    if platform == "instagram":
        _page_id, token = await get_instagram_page_credentials(db, asset)
        return token or ""
    if asset.asset_type == "page":
        return str((asset.asset_metadata or {}).get("page_access_token") or "")
    return ""


async def _subscribe_messaging_webhooks(
    db: AsyncSession, assets: list[MetaAsset]
) -> None:
    """Best-effort: point Meta's webhooks at us for messaging on the Pages
    behind the selected assets — directly (facebook select) or as an IG
    account's parent (instagram select).

    subscribed_apps REPLACES the whole subscribed-field list, so always pass
    the complete set: feed/mention keep the review and post features working
    alongside messages. Failures only warn — the selection is committed and
    a resubscribe happens on the next select.
    """
    pages: dict[str, str] = {}
    for asset in assets:
        if asset.asset_type == "page":
            token = (asset.asset_metadata or {}).get("page_access_token", "")
            if token:
                pages[asset.external_asset_id] = token
        elif asset.asset_type == "ig_account":
            page_id, token = await get_instagram_page_credentials(db, asset)
            if page_id and token:
                pages[page_id] = token
    if not pages:
        return
    adapter = get_adapter("facebook")
    for page_id, token in pages.items():
        try:
            await adapter.subscribe_page(
                page_id, token, fields=["messages", "feed", "mention"]
            )
        except Exception as e:  # noqa: BLE001 — webhook setup must not block selection
            logger.warning(
                "Page webhook subscription failed page=%s: %s", page_id, e
            )


# ── Instagram discovery (via selected Facebook Pages) ───


async def discover_instagram(db: AsyncSession, tenant_id: str) -> list[MetaAsset]:
    """Discover IG business accounts linked to the tenant's active Pages."""
    fb_conn = await get_connection(db, tenant_id, "facebook")
    if fb_conn is None:
        raise ValueError("Connect Facebook first")
    ig_conn = await get_connection(db, tenant_id, "instagram")
    if ig_conn is None:
        ig_conn = await store_connection(
            db, tenant_id, "instagram",
            {
                "access_token": decrypt_connection_token(fb_conn) or "",
                "connection_type": "via_facebook",
                "business_id": fb_conn.meta_business_id,
            },
            scopes=list(fb_conn.scopes or []),
        )
    pages = (
        await db.execute(
            select(MetaAsset).where(
                MetaAsset.tenant_id == tenant_id,
                MetaAsset.provider == "facebook",
                MetaAsset.asset_type == "page",
                MetaAsset.active == True,  # noqa: E712
            )
        )
    ).scalars().all()
    adapter = get_adapter("instagram")
    discovered = await adapter.discover_assets(
        {},
        pages=[
            {
                "external_asset_id": p.external_asset_id,
                "page_access_token": (p.asset_metadata or {}).get("page_access_token", ""),
                "name": p.name,
            }
            for p in pages
        ],
    )
    assets = await save_discovered_assets(db, tenant_id, "instagram", ig_conn, discovered)
    # Eligibility check at connect time (professional + reachable).
    token = decrypt_connection_token(ig_conn) or ""
    for asset in assets:
        eligible, detail = await adapter.check_eligibility(asset.external_asset_id, token)
        asset.status = "connected" if eligible else "ineligible"
        asset.asset_metadata = {**(asset.asset_metadata or {}), "eligibility": detail}
        db.add(asset)
    await db.commit()
    return assets


# ── Health / disconnect ──────────────────────────────────

async def validate_connection(
    db: AsyncSession, tenant_id: str, provider: str
) -> tuple[str, str]:
    """Re-check a connection against the provider. Returns (status, detail)."""
    conn = await get_connection(db, tenant_id, provider)
    if conn is None:
        raise ValueError("No connection for this tenant")
    adapter = get_adapter(provider)
    expected_ciphertext = conn.access_token_encrypted
    token = decrypt_connection_token(conn)
    ok, detail = await adapter.validate_connection(
        conn, {"access_token": token or ""}
    )
    conn.last_validated_at = _utcnow()
    if ok:
        conn.status = "active"
        conn.last_successful_api_call_at = _utcnow()
        if provider == "whatsapp":
            if conn.token_rotation_error == "rotation_unsupported":
                conn.status = "error"
            else:
                conn.token_rotation_error = None
                conn.token_rotation_attempts = 0
                conn.token_rotation_next_attempt_at = None
    elif provider == "whatsapp":
        if detail in {"auth_rejected", "missing token"}:
            from .reauth import mark_needs_reauth

            await mark_needs_reauth(
                db, conn, "auth_rejected", expected_ciphertext=expected_ciphertext,
            )
        else:
            conn.status = "error"
            conn.token_rotation_error = (
                "validation_transient" if detail == "transient_error" else "validation_failed"
            )
    else:
        conn.status = "needs_reauth"
    db.add(conn)
    await db.commit()
    logger.info(
        "Meta validate provider=%s tenant=%s ok=%s", provider, tenant_id, ok
    )
    return conn.status, detail


async def disconnect(
    db: AsyncSession,
    tenant_id: str,
    provider: str,
    revoke: bool = False,
    delete_data: bool = False,
) -> dict:
    """Disconnect (revoke token, deactivate assets) or wipe (delete everything).

    With `delete_data` the platform's channels, every message on them, the
    assets and ALL connections for the provider are hard-deleted, so a
    reconnect starts from scratch. Children cascade at the DB level except
    channel_messages, which is deleted explicitly first. Returns
    {"deleted": {table: rowcount}} for the UI to report.
    """
    counts: dict[str, int] = {}
    conn = await get_connection(db, tenant_id, provider)
    if conn is not None and revoke:
        adapter = get_adapter(provider)
        revoke_fn = getattr(adapter, "revoke", None)
        if revoke_fn is not None:
            try:
                await revoke_fn(conn, {"access_token": decrypt_connection_token(conn) or ""})
            except Exception as e:
                logger.warning("Meta revoke failed provider=%s: %s", provider, e)
    if delete_data:
        channel_ids = select(Channel.id).where(
            Channel.user_id == tenant_id, Channel.platform == provider
        )
        res = await db.execute(
            delete(ChannelMessage).where(ChannelMessage.channel_id.in_(channel_ids))
        )
        counts["messages"] = res.rowcount or 0
        res = await db.execute(
            delete(Channel).where(
                Channel.user_id == tenant_id, Channel.platform == provider
            )
        )
        counts["channels"] = res.rowcount or 0
        res = await db.execute(
            delete(MetaAsset).where(
                MetaAsset.tenant_id == tenant_id, MetaAsset.provider == provider
            )
        )
        counts["assets"] = res.rowcount or 0
        # All connections for the provider — a dev-seeded one alongside the
        # real signup must not survive and re-show its assets.
        res = await db.execute(
            delete(MetaConnection).where(
                MetaConnection.tenant_id == tenant_id,
                MetaConnection.provider == provider,
            )
        )
        counts["connections"] = res.rowcount or 0
        await db.commit()
        logger.info(
            "Meta disconnect with data deletion provider=%s tenant=%s %s",
            provider, tenant_id, counts,
        )
        return {"deleted": counts}
    # Soft disconnect takes down whatever exists — even with no connection row
    # (e.g. wiped by an earlier purge), assets and channels must not stay
    # active behind a success response.
    if conn is not None:
        conn.status = "revoked"
        conn.access_token_encrypted = None
        db.add(conn)
    # Every asset, including dev-seeded ones (list_assets hides those).
    assets = (
        await db.execute(
            select(MetaAsset).where(
                MetaAsset.tenant_id == tenant_id, MetaAsset.provider == provider
            )
        )
    ).scalars().all()
    for asset in assets:
        asset.active = False
        asset.status = "disconnected"
        db.add(asset)
    # The channels stay (messages are business data), but marked disconnected
    # so the inbox and auto-reply stop listing a number that is no longer
    # reachable. select_assets flips them back on reconnect.
    await db.execute(
        update(Channel)
        .where(Channel.user_id == tenant_id, Channel.platform == provider)
        .values(status="disconnected")
    )
    await db.commit()
    logger.info("Meta disconnect provider=%s tenant=%s", provider, tenant_id)
    return {"deleted": {}}
