#!/usr/bin/env python3
"""Uploads volume backup script for Sayvors production.

Archives ``UPLOAD_DIR`` (the Docker ``uploadsdata`` volume: private databank
documents and other files not stored in GCS) into a gzip-compressed tar stream
and uploads it to a private GCS backup bucket via Application Default
Credentials (no JSON key).

Usage:

    # One-off backup inside the api container
    python scripts/uploads_backup.py

Environment variables:

    UPLOADS_DIR         Directory to archive (default ``UPLOAD_DIR`` or
                        ``./data/uploads``)
    GCS_BACKUP_BUCKET   Private backup bucket (preferred)
    GCS_PRIVATE_BUCKET  Fallback private GCS bucket

Exit codes:

    0   Backup uploaded successfully
    1   Backup failed (missing directory/env, archive or upload failed)
"""
from __future__ import annotations

import os
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path


def _env(name: str, default: str | None = None) -> str | None:
    return os.environ.get(name) or default


def _uploads_dir() -> Path:
    return Path(
        _env("UPLOADS_DIR")
        or _env("UPLOAD_DIR")
        or "./data/uploads"
    )


def _backup_bucket() -> str:
    return _env("GCS_BACKUP_BUCKET") or _env("GCS_PRIVATE_BUCKET") or ""


def _archive_uploads(upload_dir: Path, dest: Path) -> None:
    """Create a deterministic stream-to-disk tar.gz archive of upload_dir."""
    with tarfile.open(dest, mode="w:gz") as archive:
        archive.add(str(upload_dir), arcname=".")


async def _upload_to_gcs(file_path: Path, bucket: str, object_key: str) -> None:
    from google.cloud import storage as gcs

    gcs.Client().bucket(bucket).blob(object_key).upload_from_filename(
        str(file_path), content_type="application/gzip"
    )


async def backup_once() -> int:
    """Archive the uploads directory and upload it to GCS. Returns exit code."""
    upload_dir = _uploads_dir()
    if not upload_dir.is_dir():
        print(
            f"ERROR: uploads directory does not exist: {upload_dir}",
            file=sys.stderr,
        )
        return 1

    bucket = _backup_bucket()
    if not bucket:
        print(
            "ERROR: GCS_BACKUP_BUCKET or GCS_PRIVATE_BUCKET "
            "environment variable is required",
            file=sys.stderr,
        )
        return 1

    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%S")
    archive_name = f"sayvors-uploads-{timestamp}.tar.gz"

    with tempfile.TemporaryDirectory() as tmpdir:
        archive_path = Path(tmpdir) / archive_name
        try:
            _archive_uploads(upload_dir, archive_path)
        except Exception as e:
            print(f"Archiving uploads failed: {e}", file=sys.stderr)
            return 1

        size_mb = archive_path.stat().st_size / (1024 * 1024)
        print(f"Archived {upload_dir} ({size_mb:.2f} MB compressed)")

        object_key = f"uploads/{archive_name}"
        print(f"Uploading to gs://{bucket}/{object_key} ...")
        try:
            await _upload_to_gcs(archive_path, bucket, object_key)
        except Exception as e:
            print(f"GCS upload failed: {e}", file=sys.stderr)
            return 1

        print(f"Uploads backup complete: gs://{bucket}/{object_key}")
        return 0


def main() -> None:
    import asyncio

    sys.exit(asyncio.run(backup_once()))


if __name__ == "__main__":
    main()
