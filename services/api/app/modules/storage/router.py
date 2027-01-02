"""Authenticated endpoints for tenant-owned uploads and object management.

POST   /api/v1/storage/upload          upload photo/video for posts or media
GET    /api/v1/storage/objects         list the caller's uploaded media
GET    /api/v1/storage/objects/{key}   fetch metadata for an owned object
PUT    /api/v1/storage/objects/{key}   replace the content at an owned key
DELETE /api/v1/storage/objects/{key}   delete an owned object
POST   /api/v1/storage/presign        create a temporary private download URL
"""
from __future__ import annotations

import re
from pathlib import Path
from mimetypes import guess_type

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import Response

from ...config import settings
from ...core.deps import get_current_user, get_db
from ...core.storage import public_media_base
from ..rag.models import Databank, Document
from ..users.models import User
from ..media import service as media_service
from ..team.context import tenant_id_of, require_perm, require_perm_by_method, TenantContext

router = APIRouter(
    prefix="/api/v1/storage",
    tags=["storage"],
    # Team RBAC: reading stored objects needs media.view; upload/update/
    # delete need media.manage.
    dependencies=[Depends(require_perm_by_method("media.view", "media.manage"))],
)


class ObjectOut(BaseModel):
    key: str
    url: str | None = None
    size: int
    content_type: str
    operation: str = "upload"
    bucket: str | None = None
    etag: str | None = None
    version_id: str | None = None


class PresignBody(BaseModel):
    databank_id: str = Field(..., min_length=1, max_length=80)
    filename: str = Field(..., min_length=1, max_length=255)
    expires_seconds: int = Field(900, ge=1, le=604800)


def _safe_filename(value: str) -> str:
    basename = Path(value or "upload").name
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", basename).strip("._")
    return (cleaned or "upload")[:180]


def _storage_upload_error(error: Exception) -> HTTPException:
    """Return actionable GCS failure information without exposing secrets."""
    code = type(error).__name__
    message = str(error)
    if code in {"DefaultCredentialsError", "RefreshError"}:
        detail = (
            "Google Cloud ADC credentials are unavailable to this API process. "
            "Run `gcloud auth application-default login` locally, or attach a "
            "service account with cloud-platform scope to the GCE VM, then restart."
        )
    elif code in {"Forbidden", "PermissionDenied"}:
        detail = (
            "Google Cloud Storage denied the upload. Grant Storage Object Admin "
            "on GCS_PUBLIC_BUCKET to the active ADC identity and retry."
        )
    elif code == "NotFound":
        detail = "The configured GCS_PUBLIC_BUCKET does not exist; verify GCS_PUBLIC_BUCKET."
    else:
        detail = f"GCS upload failed ({code})"
        if message:
            detail += f": {message[:180]}"
    return HTTPException(status_code=502, detail=detail)


@router.post("/upload", response_model=ObjectOut)
async def upload_object(
    request: Request,
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
):
    """Upload an image/video and return the durable public URL for post.image_urls."""
    try:
        data = await file.read(max(settings.MEDIA_MAX_MB, 1) * 1024 * 1024 + 1)
        result = await media_service.save_upload(
            tenant_id_of(user),
            _safe_filename(file.filename or "upload"),
            file.content_type,
            data,
            public_media_base(str(request.base_url)),
        )
        return ObjectOut(
            key=result["key"], url=result["image_url"], size=result["size"],
            content_type=result["content_type"], operation="upload",
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        detail = str(e)
        if "google-cloud-storage" in detail.lower() or "credentials" in detail.lower():
            detail = "GCS storage is selected, but google-cloud-storage or Google Cloud ADC credentials are unavailable to this API process. See docs/operations/google-cloud-setup.md."
        raise HTTPException(status_code=503, detail=detail[:500]) from e
    except Exception as e:
        raise _storage_upload_error(e) from e
    finally:
        await file.close()


@router.get("/objects")
async def list_objects(user: User = Depends(get_current_user)):
    """List only this tenant's media objects."""
    from ...core.storage import list_media_objects

    return list_media_objects(tenant_id_of(user))


@router.get("/objects/{key:path}")
async def get_object(key: str, user: User = Depends(get_current_user)):
    from ...core.storage import get_media

    safe_key = _owned_key(key, tenant_id_of(user))
    try:
        content = get_media(tenant_id_of(user), safe_key)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail="Object not found") from e
    except Exception as e:
        raise HTTPException(status_code=502, detail="Object storage read failed") from e
    media_type = guess_type(Path(safe_key).name)[0] or "application/octet-stream"
    return Response(content=content, media_type=media_type)


@router.put("/objects/{key:path}", response_model=ObjectOut)
async def update_object(
    key: str,
    request: Request,
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
):
    from ...core.storage import update_media

    safe_key = _owned_key(key, tenant_id_of(user))
    try:
        from ...core.storage import get_media

        get_media(tenant_id_of(user), safe_key)  # prevent PUT from creating an arbitrary new key
        data = await file.read(max(settings.MEDIA_MAX_MB, 1) * 1024 * 1024 + 1)
        if not data:
            raise ValueError("Empty file.")
        result = update_media(tenant_id_of(user), safe_key, data, file.content_type or "")
        public_url = result.get("url") or f"{public_media_base(str(request.base_url))}{settings.MEDIA_PUBLIC_PATH}/{tenant_id_of(user)}/{Path(safe_key).name}"
        return ObjectOut(
            key=safe_key, url=public_url, size=result["size"],
            content_type=result["content_type"], operation="update",
            bucket=result.get("bucket"), etag=result.get("etag"),
            version_id=result.get("version_id"),
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail="Object not found") from e
    except Exception as e:
        raise HTTPException(status_code=502, detail="Object storage update failed") from e
    finally:
        await file.close()


@router.delete("/objects/{key:path}")
async def delete_object(key: str, user: User = Depends(get_current_user)):
    from ...core.storage import delete_media

    safe_key = _owned_key(key, tenant_id_of(user))
    try:
        return delete_media(tenant_id_of(user), safe_key)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail="Object not found") from e
    except Exception as e:
        raise HTTPException(status_code=502, detail="Object storage delete failed") from e


@router.post("/presign")
async def presign_private_document(
    body: PresignBody,
    ctx: TenantContext = Depends(require_perm("media.view")),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Mint a short-lived GET URL only for a document owned by this tenant."""
    bank = (await db.execute(select(Databank.id).where(
        Databank.id == body.databank_id, Databank.user_id == tenant_id_of(user),
    ))).scalar_one_or_none()
    if not bank:
        raise HTTPException(status_code=404, detail="Databank not found")
    doc = (await db.execute(select(Document.id, Document.file_type).where(
        Document.databank_id == bank,
        Document.user_id == tenant_id_of(user),
        Document.filename == body.filename,
    ))).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    filename = f"{doc.id}.{doc.file_type}"

    from ...core.storage import presign_doc

    url = presign_doc(bank, filename, body.expires_seconds)
    return {"url": url, "expires_in": body.expires_seconds}


@router.get("/documents/{databank_id}/{filename}")
async def download_private_document(
    databank_id: str,
    filename: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Stream a tenant-owned private document through the authenticated API."""
    from ...core.storage import get_doc

    owner = (await db.execute(select(Databank.id).where(
        Databank.id == databank_id, Databank.user_id == tenant_id_of(user),
    ))).scalar_one_or_none()
    if not owner:
        raise HTTPException(status_code=404, detail="Databank not found")
    doc = (await db.execute(select(Document.id).where(
        Document.databank_id == owner,
        Document.user_id == tenant_id_of(user),
        Document.filename == filename,
    ))).scalar_one_or_none()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    try:
        content = get_doc(owner, f"{doc.id}.{doc.file_type}")
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail="Document file not found") from e
    return Response(content=content, media_type="application/octet-stream")


def _owned_key(key: str, user_id: str) -> str:
    decoded = key.strip("/")
    if decoded.startswith("media/"):
        decoded = decoded[len("media/"):]
    if not decoded.startswith(f"{user_id}/"):
        raise HTTPException(status_code=404, detail="Object not found")
    parts = decoded.split("/")
    if len(parts) != 2 or any(part in ("", ".", "..") for part in parts):
        raise HTTPException(status_code=404, detail="Object not found")
    return decoded
