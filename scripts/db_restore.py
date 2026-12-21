#!/usr/bin/env python3
"""Database restore script for Sayvors production backup rehearsal.

Downloads a PostgreSQL dump from S3 and restores it into a scratch database.

Usage:

    # Restore from S3 to a local scratch database
    DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/sayvors_test \
    S3_BACKUP_BUCKET=my-backups-bucket \
    BACKUP_KEY=backups/sayvors-db-2026-10-21T02-00-00.sql.gz \
    RESTORE_CONFIRM=drop-and-restore \
    python scripts/db_restore.py

Environment variables:

    DATABASE_URL          Target PostgreSQL connection string (required;
                          SQLAlchemy/asyncpg URLs are normalised for libpq)
    S3_BACKUP_BUCKET      Private backup bucket (preferred)
    S3_DOCS_BUCKET        Legacy fallback bucket
    AWS_S3_BUCKET         Final fallback bucket
    BACKUP_KEY            S3 key of the backup to restore (required)
    RESTORE_CONFIRM       Must be exactly ``drop-and-restore`` (required;
                          refuses to drop anything otherwise)
    AWS_REGION            AWS region (default eu-north-1)
    AWS_S3_ENDPOINT_URL   Optional S3-compatible endpoint override

Exit codes:

    0   Restore completed successfully
    1   Restore failed

The restore drops and recreates the target database first, so use a scratch
database, never production. The explicit confirmation token and database-name
allowlist are guards against accidentally pointing this at a live database.
"""
from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


def _env(name: str, default: str | None = None) -> str | None:
    return os.environ.get(name) or default


def _require_env(name: str) -> str:
    value = _env(name)
    if not value:
        print(f"ERROR: {name} environment variable is required", file=sys.stderr)
        sys.exit(1)
    return value


_SAFE_DB_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
_FORBIDDEN_DB_NAMES = {"postgres", "template0", "template1"}


def libpq_database_url(database_url: str) -> str:
    """Normalise a SQLAlchemy/asyncpg URL into one libpq tools accept."""
    for prefix in ("postgresql+asyncpg://", "postgresql+psycopg://"):
        if database_url.startswith(prefix):
            database_url = "postgresql://" + database_url[len(prefix):]
            break
    base, sep, query = database_url.partition("?")
    if sep:
        pairs: list[tuple[str, str]] = []
        for key, value in parse_qsl(query, keep_blank_values=True):
            if key == "ssl":
                key = "sslmode"
                low = value.lower()
                if low in {"true", "1", "yes"}:
                    value = "require"
                elif low in {"false", "0", "no"}:
                    value = "disable"
            pairs.append((key, value))
        return f"{base}?{urlencode(pairs)}" if pairs else base
    return base


def _require_restore_confirmation() -> None:
    """A destructive restore must be explicitly armed by the operator."""
    confirm = (_env("RESTORE_CONFIRM") or "").strip()
    if confirm != "drop-and-restore":
        raise RuntimeError(
            "Refusing to DROP and recreate a database without "
            "RESTORE_CONFIRM=drop-and-restore"
        )


def _validated_db_name(libpq_url: str) -> str:
    """Return a safe database name from the URL or raise ValueError."""
    parsed = urlsplit(libpq_url)
    db_name = parsed.path.lstrip("/")
    if not db_name or "/" in db_name:
        raise ValueError("DATABASE_URL must include a database name")
    if not _SAFE_DB_NAME.match(db_name):
        raise ValueError(
            "DATABASE_URL database name must match [A-Za-z_][A-Za-z0-9_]{0,62}"
        )
    if db_name.lower() in _FORBIDDEN_DB_NAMES:
        raise ValueError(f"Refusing to restore over system database {db_name!r}")
    return db_name


def _url_with_database(libpq_url: str, db_name: str) -> str:
    parsed = urlsplit(libpq_url)
    return urlunsplit((
        parsed.scheme,
        parsed.netloc,
        f"/{db_name}",
        parsed.query,
        parsed.fragment,
    ))


async def _download_from_s3(
    bucket: str,
    s3_key: str,
    dest: Path,
    region: str,
    endpoint_url: str | None,
) -> None:
    """Download a file from S3."""
    import boto3
    from botocore.config import Config

    s3_client = boto3.client(
        "s3",
        config=Config(retries={"max_attempts": 3}),
        endpoint_url=endpoint_url,
        region_name=region,
    )
    s3_client.download_file(Bucket=bucket, Key=s3_key, Filename=str(dest))


async def _gunzip(path: Path) -> Path:
    """Gunzip a file in place. Returns path to the ungzipped file."""
    sql_path = path.with_suffix("")
    proc = await asyncio.create_subprocess_exec(
        "gunzip",
        "-k",
        "-f",
        str(path),
    )
    await proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError("gunzip failed")
    return sql_path


async def _pg_restore(libpq_url: str, db_name: str, sql_path: Path) -> None:
    """Restore a pg_dump custom-format dump into the target database.

    The caller must already have validated ``db_name`` and armed restore
    confirmation; this function quotes the identifier and checks every exit
    code so a failed DROP cannot be followed by a misleading "success".
    """
    quoted = f'"{db_name}"'
    admin_url = _url_with_database(libpq_url, "postgres")

    drop_proc = await asyncio.create_subprocess_exec(
        "psql",
        admin_url,
        "-v", "ON_ERROR_STOP=1",
        "-c", f"DROP DATABASE IF EXISTS {quoted};",
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    _, drop_err = await drop_proc.communicate()
    if drop_proc.returncode != 0:
        raise RuntimeError(
            "Failed to drop target database: "
            + drop_err.decode(errors="ignore")[:500]
        )

    create_proc = await asyncio.create_subprocess_exec(
        "psql",
        admin_url,
        "-v", "ON_ERROR_STOP=1",
        "-c", f"CREATE DATABASE {quoted};",
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    _, create_err = await create_proc.communicate()
    if create_proc.returncode != 0:
        raise RuntimeError(
            "Failed to create target database: "
            + create_err.decode(errors="ignore")[:500]
        )

    restore_proc = await asyncio.create_subprocess_exec(
        "pg_restore",
        "--no-owner",
        "--no-privileges",
        "-d", libpq_url,
        str(sql_path),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    _, restore_err = await restore_proc.communicate()
    if restore_proc.returncode != 0:
        raise RuntimeError(
            "pg_restore failed: "
            + restore_err.decode(errors="ignore")[:500]
        )


async def restore_once() -> int:
    """Download a backup from S3 and restore it. Returns exit code."""
    try:
        _require_restore_confirmation()
    except RuntimeError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    database_url = libpq_database_url(_require_env("DATABASE_URL"))
    try:
        db_name = _validated_db_name(database_url)
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    bucket = (
        _env("S3_BACKUP_BUCKET")
        or _env("S3_DOCS_BUCKET")
        or _env("AWS_S3_BUCKET")
        or ""
    )
    if not bucket:
        print(
            "ERROR: S3_BACKUP_BUCKET, S3_DOCS_BUCKET or AWS_S3_BUCKET "
            "environment variable is required",
            file=sys.stderr,
        )
        return 1
    s3_key = _require_env("BACKUP_KEY")

    region = _env("AWS_REGION", "eu-north-1")
    endpoint_url = _env("AWS_S3_ENDPOINT_URL") or None

    with tempfile.TemporaryDirectory() as tmpdir:
        gz_path = Path(tmpdir) / Path(s3_key).name
        print(f"Downloading s3://{bucket}/{s3_key} ...")
        try:
            await _download_from_s3(bucket, s3_key, gz_path, region, endpoint_url)
        except Exception as e:
            print(f"S3 download failed: {e}", file=sys.stderr)
            return 1

        print("Decompressing ...")
        try:
            sql_path = await _gunzip(gz_path)
        except RuntimeError as e:
            print(f"{e}", file=sys.stderr)
            return 1

        print(f"Restoring into {db_name} ...")
        try:
            await _pg_restore(database_url, db_name, sql_path)
        except (RuntimeError, ValueError) as e:
            print(f"{e}", file=sys.stderr)
            return 1

        print("Restore complete.")
        return 0


def main() -> None:
    exit_code = asyncio.run(restore_once())
    sys.exit(exit_code)


if __name__ == "__main__":
    main()