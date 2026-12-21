#!/usr/bin/env python3
"""Uploads volume backup script for Sayvors production.

Archives ``UPLOAD_DIR`` (the Docker ``uploadsdata`` volume: private databank
documents, generated media artifacts and other files not stored in S3) into
a gzip-compressed tar stream and uploads it to the private backup bucket.

Usage:

    # One-off backup inside the api container
    python scripts/uploads_backup.py

Environment variables:

    UPLOADS_DIR          Directory to archive (default ``UPLOAD_DIR`` or
                         ``./data/uploads``)
    S3_BACKUP_BUCKET     Private S3 backup bucket (preferred)
    S3_DOCS_BUCKET       Legacy fallback bucket if S3_BACKUP_BUCKET is unset
    AWS_S3_BUCKET        Final fallback bucket if both above are unset
    AWS_REGION           AWS region (default eu-north-1)
    AWS_S3_ENDPOINT_URL  Optional S3-compatible endpoint override

Exit codes:

    0   Backup uploaded successfully
    1   Backup failed (missing directory/env, archive or upload failed)

The default bucket order keeps this script compatible with deployments that
have not yet set a dedicated S3_BACKUP_BUCKET; production should point
S3_BACKUP_BUCKET at a private, versioned bucket separate from tenant docs and
the public media bucket.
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
    return (
        _env("S3_BACKUP_BUCKET")
        or _env("S3_DOCS_BUCKET")
        or _env("AWS_S3_BUCKET")
        or ""
    )


def _archive_uploads(upload_dir: Path, dest: Path) -> None:
    """Create a deterministic stream-to-disk tar.gz archive of upload_dir."""
    with tarfile.open(dest, mode="w:gz") as archive:
        archive.add(str(upload_dir), arcname=".")


async def _upload_to_s3(
    file_path: Path,
    bucket: str,
    s3_key: str,
    region: str,
    endpoint_url: str | None,
) -> None:
    import boto3
    from botocore.config import Config

    s3_client = boto3.client(
        "s3",
        config=Config(retries={"max_attempts": 3}),
        endpoint_url=endpoint_url,
        region_name=region,
    )
    s3_client.upload_file(
        Filename=str(file_path),
        Bucket=bucket,
        Key=s3_key,
        ExtraArgs={"ServerSideEncryption": "AES256"},
    )


async def backup_once() -> int:
    """Archive the uploads directory and upload it to S3. Returns exit code."""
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
            "ERROR: S3_BACKUP_BUCKET, S3_DOCS_BUCKET or AWS_S3_BUCKET "
            "environment variable is required",
            file=sys.stderr,
        )
        return 1

    region = _env("AWS_REGION", "eu-north-1")
    endpoint_url = _env("AWS_S3_ENDPOINT_URL") or None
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

        s3_key = f"uploads/{archive_name}"
        print(f"Uploading to s3://{bucket}/{s3_key} ...")
        try:
            await _upload_to_s3(archive_path, bucket, s3_key, region, endpoint_url)
        except Exception as e:
            print(f"S3 upload failed: {e}", file=sys.stderr)
            return 1

        print(f"Uploads backup complete: s3://{bucket}/{s3_key}")
        return 0


def main() -> None:
    import asyncio

    sys.exit(asyncio.run(backup_once()))


if __name__ == "__main__":
    main()
