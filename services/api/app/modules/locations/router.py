"""Locations API — list, read and update business locations.

GET    /api/v1/locations/                list native Google listings
GET    /api/v1/locations/groups          named sets of listings for bulk actions
POST   /api/v1/locations/groups          create a group
PATCH  /api/v1/locations/groups/{id}     rename / change members
DELETE /api/v1/locations/groups/{id}     delete a group
GET    /api/v1/locations/{listing_id}    merged profile (Google snapshot + local store)
GET    /api/v1/locations/{listing_id}/google-status  Google edit lifecycle (cached, polled)
PUT    /api/v1/locations/{listing_id}    update (description pushes to Google)
"""
from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Response, UploadFile, File
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...config import settings
from ...core.deps import get_current_user, get_db
from ...core.upstream_errors import upstream_http_error
from ..auth.rate_limit import rate_limit
from ..users.models import User
from . import service
from . import bulk as bulk_service
from . import map_links
from .schemas import (
    GoogleAccountOut,
    GoogleLocationMatchOut,
    LocationCategoryOut,
    LocationAttributeMetadataOut,
    LocationCreateIn,
    LocationCreateOut,
    LocationGoogleStatusOut,
    LocationGroupIn,
    LocationGroupOut,
    LocationGroupUpdate,
    LocationProfileOut,
    LocationSearchIn,
    LocationSummary,
    LocationUpdate,
    MapPinOut,
    MapPinResolveIn,
)
from ..team.context import tenant_id_of, require_perm, TenantContext

router = APIRouter(prefix="/api/v1/locations", tags=["locations"])
logger = logging.getLogger(__name__)

CREATE_RATE_LIMIT_PER_HOUR = 5


def _google_create_config_error() -> str | None:
    """Return a tenant-safe message when Google OAuth app secrets are absent.

    The detailed reason is for logs/development only. Production tenants must
    never see a secret name or "secrets not found".
    """
    if settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET:
        return None
    logger.error("Google location creation: OAuth API secrets not found (temporary)")
    if settings.ENVIRONMENT in {"development", "test"}:
        return "Google API secrets not found (temporary)."
    return "Location creation is temporarily unavailable. Try again shortly."


@router.get("", response_model=list[LocationSummary])
async def list_locations(
    ctx: TenantContext = Depends(require_perm("locations.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Every native Google listing for the tenant, with live review stats."""
    from sqlalchemy import func

    from ..analytics.models import ReviewInsight

    uid = tenant_id_of(user)
    channels = await service.native_channels(
        db, uid, statuses=("active", "expired")
    )
    stats: dict[str, tuple[float | None, int]] = {}
    if channels:
        rows = (
            await db.execute(
                select(
                    ReviewInsight.channel_id,
                    func.avg(ReviewInsight.rating),
                    func.count(),
                )
                .where(
                    ReviewInsight.channel_id.in_([ch.id for ch in channels]),
                    ReviewInsight.removed_at.is_(None),
                )
                .group_by(ReviewInsight.channel_id)
            )
        ).all()
        stats = {
            channel_id: (float(avg) if avg is not None else None, int(total))
            for channel_id, avg, total in rows
        }

    # Pin image per listing: published profile photo first (the merchant's
    # chosen face for the place), else the first published photo. One
    # windowed query for the whole tenant. Cosmetic only — a media hiccup
    # logs and degrades to initials pins instead of failing the list.
    logo_by_listing: dict[str, str] = {}
    listing_ids = [service.listing_id_of(channel) for channel in channels]
    if listing_ids:
        try:
            from ..media.models import LocationMedia

            ranked = (
                select(
                    LocationMedia.listing_id,
                    LocationMedia.image_url,
                    func.row_number()
                    .over(
                        partition_by=LocationMedia.listing_id,
                        order_by=[
                            LocationMedia.is_profile.desc(),
                            LocationMedia.created_at.asc(),
                        ],
                    )
                    .label("rn"),
                )
                .where(
                    LocationMedia.listing_id.in_(listing_ids),
                    LocationMedia.status == "published",
                    LocationMedia.type == "PHOTO",
                )
                .subquery()
            )
            rows = (
                await db.execute(
                    select(ranked.c.listing_id, ranked.c.image_url).where(ranked.c.rn == 1)
                )
            ).all()
            logo_by_listing = {lid: url for lid, url in rows if lid and url}
        except Exception:
            logger.exception(
                "Location pin logos failed to load; falling back to initials pins"
            )

    out: list[LocationSummary] = []
    verification = await service.verification_states(
        db, [channel.id for channel in channels]
    )
    coords = await service.ensure_channel_coordinates(db, channels)
    for channel in channels:
        meta = service.channel_meta(channel)
        rating, reviews = stats.get(channel.id, (None, 0))
        listing_id = service.listing_id_of(channel)
        lat, lng = coords.get(channel.id, (None, None))
        out.append(LocationSummary(
            listing_id=listing_id,
            name=channel.display_name or "Google location",
            address=meta.get("address"),
            phone=meta.get("phone"),
            website=meta.get("website"),
            maps_url=meta.get("maps_url"),
            status=channel.status,
            is_verified=verification.get(
                channel.id,
                service.channel_has_published_listing(channel),
            ),
            rating=rating,
            reviews=reviews,
            latitude=lat,
            longitude=lng,
            logo_url=logo_by_listing.get(listing_id),
            source="google",
        ))
    return out


# Declared before /{listing_id} so "groups" is never swallowed as a listing ID.
@router.get("/groups", response_model=list[LocationGroupOut])
async def list_location_groups(
    ctx: TenantContext = Depends(require_perm("locations.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await service.list_groups(db, tenant_id_of(user))


@router.post("/groups", response_model=LocationGroupOut, status_code=201)
async def create_location_group(
    body: LocationGroupIn,
    ctx: TenantContext = Depends(require_perm("locations.manage")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        return await service.create_group(db, tenant_id_of(user), body.name, body.listing_ids)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.patch("/groups/{group_id}", response_model=LocationGroupOut)
async def update_location_group(
    group_id: str,
    body: LocationGroupUpdate,
    ctx: TenantContext = Depends(require_perm("locations.manage")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        out = await service.update_group(db, tenant_id_of(user), group_id, body.name, body.listing_ids)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if out is None:
        raise HTTPException(status_code=404, detail="Group not found")
    return out


@router.delete("/groups/{group_id}", status_code=204)
async def delete_location_group(
    group_id: str,
    ctx: TenantContext = Depends(require_perm("locations.manage")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if not await service.delete_group(db, tenant_id_of(user), group_id):
        raise HTTPException(status_code=404, detail="Group not found")
    return Response(status_code=204)


@router.get("/bulk-data")
async def get_bulk_data(
    ctx: TenantContext = Depends(require_perm("locations.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return current listing data as JSON for the in-browser spreadsheet editor."""
    return await bulk_service.build_template_data(db, tenant_id_of(user))

@router.get("/bulk-template")
async def download_bulk_template(
    ctx: TenantContext = Depends(require_perm("locations.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Download a CSV template pre-filled with current listing data."""
    csv_text = await bulk_service.build_template_csv(db, tenant_id_of(user))
    return Response(
        content=csv_text,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="locations_bulk_template.csv"'},
    )


@router.post("/bulk-upload")
async def upload_bulk_csv(
    file: UploadFile = File(...),
    ctx: TenantContext = Depends(require_perm("locations.manage")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Upload a CSV file to bulk-update listing information."""
    # Bulk edit is a plan feature; deny before reading the file.
    from ..billing.entitlements import check_feature

    await check_feature(tenant_id_of(user), "bulk_edit_csv")
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="File must be a .csv")
    content = await file.read()
    if len(content) > bulk_service.MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail=f"File too large (max {bulk_service.MAX_FILE_BYTES // (1024*1024)} MB)")
    try:
        csv_text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="File must be UTF-8 encoded")
    try:
        report = await bulk_service.apply_bulk_csv(db, tenant_id_of(user), csv_text)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return report

@router.get("/categories", response_model=list[LocationCategoryOut])
async def list_location_categories(
    q: str = Query("", max_length=120),
    region: str = Query(..., min_length=2, max_length=2),
    exact: bool = Query(False),
    ctx: TenantContext = Depends(require_perm("locations.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Search Google's category catalog for the create-location wizard.

    The picker never invents a category: Google returns the display name and
    stable ID, and create resolves the selected name again server-side.
    ``exact`` is only set when the user picks a name, so search-as-you-type
    never pays for a full-catalog resolve.
    """
    try:
        return await service.list_google_categories(
            db, tenant_id_of(user), q, region.upper(), exact=exact
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/search", response_model=list[GoogleLocationMatchOut])
async def search_location_candidates(
    body: LocationSearchIn,
    ctx: TenantContext = Depends(require_perm("locations.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Check GoogleLocations before creating a new listing."""
    try:
        return await service.search_google_locations(
            db, tenant_id_of(user), body.model_dump()
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise upstream_http_error(e, context="Google location search failed") from None


@router.post("", response_model=LocationCreateOut, status_code=201)
async def create_location(
    body: LocationCreateIn,
    ctx: TenantContext = Depends(require_perm("locations.manage")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Create a location on Google and persist it as a native channel."""
    from ..billing.entitlements import get_entitlements, entitlement_403
    from ..channels.models import Channel

    tid = tenant_id_of(user)
    ent = await get_entitlements(tid, db)
    existing = (
        await db.execute(
            select(Channel.id).where(
                Channel.user_id == tid,
                Channel.platform == "google_reviews",
                Channel.status.in_(("active",)),
            )
        )
    ).scalars().all()
    if not ent.location_quota_ok(len(existing)):
        raise entitlement_403(
            f"Location limit reached for plan '{ent.plan_slug}' (max {ent.max_locations}). Upgrade to add more.",
            "quota",
        )
    config_error = _google_create_config_error()
    if config_error:
        raise HTTPException(status_code=503, detail=config_error)
    if not await rate_limit(
        f"loc:create:{tid}", CREATE_RATE_LIMIT_PER_HOUR, 3600, fail_closed=False
    ):
        raise HTTPException(
            status_code=429,
            detail="Too many location creation attempts. Try again later.",
        )
    try:
        return await service.create_google_location(
            db, tid, body.model_dump()
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise upstream_http_error(e, context="Google location create failed") from None


@router.get("/google-accounts", response_model=list[GoogleAccountOut])
async def google_accounts(
    ctx: TenantContext = Depends(require_perm("locations.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Connected Business Profile accounts available to target on create."""
    return await service.google_accounts(db, tenant_id_of(user))


@router.post("/map-pin", response_model=MapPinOut)
async def resolve_map_pin(
    body: MapPinResolveIn,
    ctx: TenantContext = Depends(require_perm("locations.view")),
    user: User = Depends(get_current_user),
):
    """Resolve a Google Maps link or coordinates for the no-map pin fallback.

    The lookup can make one outbound request for a short share link, so it is
    rate-limited per tenant and confined to the Google-host allowlist by
    ``map_links``. Long links and plain coordinates never touch the network.
    """
    tid = tenant_id_of(user)
    if not await rate_limit(
        f"loc:map-pin:{tid}", 30, 3600, fail_closed=False
    ):
        raise HTTPException(
            status_code=429,
            detail="Too many map link lookups. Try again later.",
        )
    try:
        latitude, longitude, source = await asyncio.to_thread(
            map_links.resolve_map_pin, body.value
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    except Exception:
        logger.warning("Map pin resolution failed", exc_info=True)
        raise HTTPException(
            status_code=400,
            detail=(
                "That link could not be resolved. Paste the full Google Maps "
                "URL or the coordinates."
            ),
        ) from None
    return MapPinOut(
        latitude=latitude, longitude=longitude, source=source
    )


@router.get("/{listing_id}", response_model=LocationProfileOut)
async def get_location(
    listing_id: str,
    ctx: TenantContext = Depends(require_perm("locations.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await service.get_profile(db, tenant_id_of(user), listing_id)


# Attribute metadata is category/country data fetched from Google; a tenant
# opening the Attributes tab (or switching branches) must not be able to
# amplify a shared project quota by hammering the endpoint.
ATTRIBUTE_RATE_MAX = 120
ATTRIBUTE_RATE_WINDOW_SECONDS = 3600


@router.get(
    "/{listing_id}/attributes",
    response_model=list[LocationAttributeMetadataOut],
)
async def get_location_attributes(
    listing_id: str,
    ctx: TenantContext = Depends(require_perm("locations.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Attribute metadata Google offers for this location's category/country."""
    tid = tenant_id_of(user)
    if not await rate_limit(
        f"loc:attributes:{tid}",
        ATTRIBUTE_RATE_MAX,
        ATTRIBUTE_RATE_WINDOW_SECONDS,
        fail_closed=False,
    ):
        raise HTTPException(
            status_code=429,
            detail="Too many attribute lookups. Try again later.",
        )
    try:
        return await service.get_attribute_metadata(db, tid, listing_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    except RuntimeError as e:
        raise upstream_http_error(e, context="Google location attributes failed") from None


@router.get("/{listing_id}/health")
async def get_location_health(
    listing_id: str,
    ctx: TenantContext = Depends(require_perm("locations.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """0-100 profile health with fix-next findings (stored data + live Google attributes)."""
    from . import health

    try:
        return await health.location_health(db, tenant_id_of(user), listing_id)
    except health.LocationNotFound as e:
        raise HTTPException(status_code=404, detail=str(e)) from None


@router.get("/{listing_id}/google-status", response_model=LocationGoogleStatusOut)
async def get_location_google_status(
    listing_id: str,
    force: bool = False,
    ctx: TenantContext = Depends(require_perm("locations.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Google's per-field edit lifecycle, cached and quota-budgeted.

    The page polls this every minute while a section is in review. ``force``
    is the "Check now" button; it bypasses the cache TTL but not the budget,
    so one user cannot spend the project's quota.
    """
    return await service.get_google_status(
        db, tenant_id_of(user), listing_id, force=force
    )


@router.put("/{listing_id}", response_model=LocationProfileOut)
async def update_location(
    listing_id: str,
    body: LocationUpdate,
    ctx: TenantContext = Depends(require_perm("locations.manage")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        return await service.update_profile(
            db,
            tenant_id_of(user),
            listing_id,
            description=body.description,
            categories=body.categories.model_dump() if body.categories else None,
            hours=body.hours.model_dump() if body.hours else None,
            service_area=body.service_area,
            attributes=body.attributes,
            opening_date=body.opening_date.isoformat() if body.opening_date else None,
            name=body.name,
            phone=body.phone,
            website=body.website,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise upstream_http_error(e, context="Location provider failed") from None
