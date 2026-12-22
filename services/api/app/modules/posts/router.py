"""Posts API — create, read, update, delete, publish, sync.

POST   /api/v1/posts                 create (publish now | schedule | draft)
GET    /api/v1/posts                 list (?listing_id=)
GET    /api/v1/posts/{post_id}       read one
PUT    /api/v1/posts/{post_id}       update (status flips to published publish now)
DELETE /api/v1/posts/{post_id}       delete permanently
POST   /api/v1/posts/{post_id}/publish   publish a draft/scheduled/failed post now
POST   /api/v1/posts/sync            publish all due scheduled posts (admin/ops only)

The collection endpoints also accept a trailing slash (`/api/v1/posts/`) as a
backwards-compatible alias; the slashless paths are canonical.
"""
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.deps import get_current_user, get_db, require_admin
from ...core.upstream_errors import upstream_http_error
from ..auth.rate_limit import rate_limit
from ..users.models import User
from . import service
from .schemas import (
    AiDraftRequest,
    AiDraftResponse,
    GooglePostUpdate,
    PostCreate,
    PostOut,
    PostStatsOut,
    PostUpdate,
    PublishResult,
    SyncMetricsRequest,
    SyncMetricsResult,
    SyncResult,
)
from ..team.context import tenant_id_of, require_perm, TenantContext, require_perm

router = APIRouter(prefix="/api/v1/posts", tags=["posts"])


def _out(result: dict) -> PostOut:
    return PostOut(**result["post"])


@router.post("/", response_model=PublishResult, status_code=201, include_in_schema=False)
@router.post("", response_model=PublishResult, status_code=201)
async def create_post(
    body: PostCreate,
    ctx: TenantContext = Depends(require_perm("posts.create")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Scheduling is a plan feature: deny before any work if the tenant's
    # effective plan lacks it. Instant "publish" and "draft" stay open.
    if body.action == "schedule":
        from ..billing.entitlements import check_feature

        await check_feature(tenant_id_of(user), "scheduling")
    try:
        result = await service.create_post(db, tenant_id_of(user), body.model_dump())
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise upstream_http_error(
            e,
            context="Posts provider failed",
            detail="The publishing provider is temporarily unavailable. Try again shortly.",
        ) from None
    return PublishResult(
        post=_out(result),
        google_published=result["google_published"],
        images_sent=result["images_sent"],
        images_skipped=result["images_skipped"],
    )


@router.get("/", response_model=list[PostOut], include_in_schema=False)
@router.get("", response_model=list[PostOut])
async def list_posts(
    listing_id: str | None = Query(None, max_length=64),
    ctx: TenantContext = Depends(require_perm("posts.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    rows = await service.list_posts(db, tenant_id_of(user), listing_id)
    return [PostOut(**r) for r in rows]


@router.get("/stats", response_model=PostStatsOut)
async def get_post_stats(
    ctx: TenantContext = Depends(require_perm("posts.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Per-status post counts for the dashboard glance card (no 200-row cap)."""
    return PostStatsOut(**await service.post_stats(db, tenant_id_of(user)))


@router.post("/sync-metrics", response_model=SyncMetricsResult)
async def sync_post_metrics(
    body: SyncMetricsRequest,
    ctx: TenantContext = Depends(require_perm("posts.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Pull per-post views + CTA clicks from Google (reportInsights).

    Called by the posts UI on feed load; numbers land on the rows and come
    back for in-place refresh. Needs a connected native Google channel —
    unconnected tenants get a note, never an error. Rate limited to
    30/hour per tenant (the whole point is one or two calls per visit)."""
    import sys as _sys

    if not _sys.modules.get("pytest") and not await rate_limit(
        f"post-metrics:{user.id}", 30, 3600
    ):
        raise HTTPException(status_code=429, detail="Metrics sync limit reached. Try again later.")
    try:
        result = await service.sync_post_metrics(db, tenant_id_of(user), body.listing_id)
    except RuntimeError as e:
        raise upstream_http_error(
            e,
            context="Posts provider failed",
            detail="The publishing provider is temporarily unavailable. Try again shortly.",
        ) from None
    return SyncMetricsResult(
        checked=result["checked"],
        matched=result["matched"],
        synced=result["synced"],
        posts=[PostOut(**p) for p in result["posts"]],
        note=result.get("note"),
    )


@router.post("/ai-draft", response_model=AiDraftResponse)
async def ai_draft_post(
    body: AiDraftRequest,
    ctx: TenantContext = Depends(require_perm("posts.create")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """AI-draft composer fields (description + tags + keywords) from a title."""
    import logging as _logging
    import sys

    if not sys.modules.get("pytest") and not await rate_limit(f"aidraft:{user.id}", 30, 60):
        raise HTTPException(status_code=429, detail="Too many requests")
    try:
        result = await service.draft_post_content(
            db, tenant_id_of(user), body.title, body.post_type,
            body.business_name, body.location_name,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        # Users see "try again" only. Model names, keys and provider
        # internals stay in the server log, never in the response.
        _logging.getLogger(__name__).warning("ai-draft failed for user %s: %s", user.id, e)
        raise HTTPException(status_code=502, detail="AI drafting failed. Try again.")
    return AiDraftResponse(**result)


@router.get("/{post_id}", response_model=PostOut)
async def get_post(
    post_id: str,
    ctx: TenantContext = Depends(require_perm("posts.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    post = await service._owned_post(db, tenant_id_of(user), post_id)
    if post is None:
        raise HTTPException(status_code=404, detail="Post not found.")
    return PostOut(**service._serialize(post))


@router.put("/{post_id}", response_model=PublishResult)
async def update_post(
    post_id: str,
    body: PostUpdate,
    ctx: TenantContext = Depends(require_perm("posts.create")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Moving a post into the scheduled state consumes the scheduling feature,
    # same as creating one with action=schedule.
    if body.status == "scheduled":
        from ..billing.entitlements import check_feature

        await check_feature(tenant_id_of(user), "scheduling")
    try:
        result = await service.update_post(
            db, tenant_id_of(user), post_id,
            # exclude_unset: explicit null cancels (delete_at), absent
            # keys stay untouched.
            {k: v for k, v in body.model_dump(exclude_unset=True).items()},
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise upstream_http_error(
            e,
            context="Posts provider failed",
            detail="The publishing provider is temporarily unavailable. Try again shortly.",
        ) from None
    return PublishResult(
        post=_out(result),
        google_published=result["google_published"],
        images_sent=result["images_sent"],
        images_skipped=result["images_skipped"],
    )


@router.delete("/{post_id}", status_code=204)
async def delete_post(
    post_id: str,
    ctx: TenantContext = Depends(require_perm("posts.publish")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        await service.delete_post(db, tenant_id_of(user), post_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


# ── Editing / removing posts that already live on Google ──────────────────

@router.patch("/{post_id}/google", response_model=PublishResult)
async def update_google_post(
    post_id: str,
    body: GooglePostUpdate,
    ctx: TenantContext = Depends(require_perm("posts.create")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Edit a post that lives on Google; the change is pushed to Google."""
    try:
        result = await service.update_google_post(
            db, tenant_id_of(user), post_id, body.model_dump(exclude_unset=True)
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise upstream_http_error(
            e,
            context="Posts provider failed",
            detail="Google could not apply that change. Try again shortly.",
        ) from None
    return PublishResult(
        post=_out(result),
        google_published=result["google_published"],
        images_sent=0,
        images_skipped=0,
    )


@router.delete("/{post_id}/google", status_code=204)
async def delete_google_post(
    post_id: str,
    ctx: TenantContext = Depends(require_perm("posts.publish")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Remove a post from Google, then drop the local mirror row."""
    try:
        await service.delete_google_post(db, tenant_id_of(user), post_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except RuntimeError as e:
        raise upstream_http_error(
            e,
            context="Posts provider failed",
            detail="Google could not remove that post. Try again shortly.",
        ) from None


@router.post("/{post_id}/publish", status_code=202)
async def publish_post_now(
    post_id: str,
    ctx: TenantContext = Depends(require_perm("posts.publish")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        job = await service.submit_publish_job(db, tenant_id_of(user), post_id)
        await db.commit()
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"job_id": job.id, "status": job.status, "lane": job.lane}


@router.post("/sync", response_model=SyncResult)
async def sync_due_posts(
    request: Request,
    _admin: dict = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Run one worker pass on demand (admin/ops only — the real worker runs
    its own loop; any authenticated tenant must not be able to trigger a
    GLOBAL publish/delete pass). Rate limited to 6/hour per IP."""
    ip = request.client.host if request.client else "unknown"
    if not await rate_limit(f"posts-sync:{ip}", 6, 3600):
        raise HTTPException(status_code=429, detail="Sync rate limit exceeded. Try again later.")
    result = await service.publish_due(db)
    gone = await service.delete_due(db)
    result["deleted"] = gone["deleted"]
    return SyncResult(**result)
