"""Deployment hardening guards (DEPLOY-1..4 repo-side fixes).

Covers the code/config protections that do not require a live server:
- libpq URL normalisation and streaming pg_dump for admin + host scripts
- guarded, confirming restore target validation
- uploads-volume backup archive
- Compose env_file/escaping, uploads mount, production digest pinning,
  production env template, and promotion workflow shape.
"""
from __future__ import annotations

import asyncio
import importlib.util
import tarfile
from pathlib import Path

import pytest

from app.modules.admin import backup as backup_mod

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPTS_DIR = REPO_ROOT / "scripts"


def _load_script(name: str):
    path = SCRIPTS_DIR / name
    spec = importlib.util.spec_from_file_location(f"_deploy_test_{name}", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _text(relative: str) -> str:
    return (REPO_ROOT / relative).read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# DEPLOY-2: backups/restore
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw, expected", [
    (
        "postgresql+asyncpg://u:p@db:5432/sayvors?ssl=require",
        "postgresql://u:p@db:5432/sayvors?sslmode=require",
    ),
    (
        "postgresql+psycopg://u:p@db:5432/sayvors?ssl=false&application_name=x",
        "postgresql://u:p@db:5432/sayvors?sslmode=disable&application_name=x",
    ),
    (
        "postgresql+asyncpg://u:p@db:5432/sayvors?ssl=1",
        "postgresql://u:p@db:5432/sayvors?sslmode=require",
    ),
    (
        "postgresql://u:p@db:5432/sayvors",
        "postgresql://u:p@db:5432/sayvors",
    ),
])
def test_libpq_url_normalisation(raw, expected):
    assert backup_mod.libpq_database_url(raw) == expected
    for script in ("db_backup.py", "db_restore.py"):
        mod = _load_script(script)
        assert mod.libpq_database_url(raw) == expected


def test_admin_pg_dump_streams_stdout_to_file(monkeypatch, tmp_path):
    monkeypatch.setattr(
        backup_mod.settings,
        "DATABASE_URL",
        "postgresql+asyncpg://u:p@db:5432/sayvors?ssl=require",
    )
    seen = {}

    async def _fake_exec(*args, **kwargs):
        seen["args"] = args
        seen["stdout"] = kwargs["stdout"]
        kwargs["stdout"].write(b"PGDUMP")
        kwargs["stdout"].flush()

        class _Proc:
            returncode = 0

            async def communicate(self):
                return (None, b"")

        return _Proc()

    monkeypatch.setattr(backup_mod.asyncio, "create_subprocess_exec", _fake_exec)
    path = asyncio.run(backup_mod._pg_dump(tmp_path))
    assert path.read_bytes() == b"PGDUMP"
    assert seen["args"][1] == "postgresql://u:p@db:5432/sayvors?sslmode=require"
    assert seen["stdout"] is not asyncio.subprocess.PIPE


def test_backup_script_streams_without_memory_pipe(monkeypatch, tmp_path):
    script = _load_script("db_backup.py")
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql+asyncpg://u:p@db:5432/sayvors?ssl=require"
    )
    seen = {}

    async def _fake_exec(*args, **kwargs):
        seen["args"] = args
        seen["stdout"] = kwargs["stdout"]
        kwargs["stdout"].write(b"PGDUMP")

        class _Proc:
            returncode = 0

            async def communicate(self):
                return (None, b"")

        return _Proc()

    monkeypatch.setattr(script.asyncio, "create_subprocess_exec", _fake_exec)
    path = asyncio.run(script._pg_dump(tmp_path))
    assert path.read_bytes() == b"PGDUMP"
    assert seen["args"][1] == "postgresql://u:p@db:5432/sayvors?sslmode=require"
    assert seen["stdout"] is not asyncio.subprocess.PIPE


def test_backup_bucket_prefers_dedicated_backup_bucket(monkeypatch):
    monkeypatch.delenv("S3_BACKUP_BUCKET", raising=False)
    monkeypatch.setattr(backup_mod.settings, "S3_DOCS_BUCKET", "docs-bucket")
    assert backup_mod._backup_bucket() == "docs-bucket"
    monkeypatch.setenv("S3_BACKUP_BUCKET", "backup-bucket")
    assert backup_mod._backup_bucket() == "backup-bucket"

    class _Cfg:
        bucket = "explicit-bucket"

    assert backup_mod._backup_bucket(_Cfg()) == "explicit-bucket"


def test_restore_requires_confirmation_and_safe_db_name(monkeypatch):
    restore = _load_script("db_restore.py")

    monkeypatch.delenv("RESTORE_CONFIRM", raising=False)
    with pytest.raises(RuntimeError):
        restore._require_restore_confirmation()
    monkeypatch.setenv("RESTORE_CONFIRM", "yes")
    with pytest.raises(RuntimeError):
        restore._require_restore_confirmation()
    monkeypatch.setenv("RESTORE_CONFIRM", "drop-and-restore")
    restore._require_restore_confirmation()

    url = restore.libpq_database_url(
        "postgresql+asyncpg://u:p@db:5432/scratch_restore?ssl=require"
    )
    assert url == "postgresql://u:p@db:5432/scratch_restore?sslmode=require"
    assert restore._validated_db_name(url) == "scratch_restore"
    assert (
        restore._url_with_database(url, "postgres")
        == "postgresql://u:p@db:5432/postgres?sslmode=require"
    )

    for bad in ("postgres", "template0", "template1", "bad-name", "a/b", ""):
        with pytest.raises(ValueError):
            restore._validated_db_name(f"postgresql://u:p@db:5432/{bad}")


def test_restore_refuses_without_confirmation_or_bad_target(monkeypatch, capsys):
    restore = _load_script("db_restore.py")
    monkeypatch.delenv("RESTORE_CONFIRM", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@db/scratch")
    # Both guards fire before any S3 or subprocess call.
    assert asyncio.run(restore.restore_once()) == 1
    assert "RESTORE_CONFIRM=drop-and-restore" in capsys.readouterr().err

    monkeypatch.setenv("RESTORE_CONFIRM", "drop-and-restore")
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@db/postgres")
    assert asyncio.run(restore.restore_once()) == 1
    assert "Refusing to restore over system database" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# DEPLOY-4: uploads backup
# ---------------------------------------------------------------------------

def test_uploads_backup_archive_and_bucket_preference(monkeypatch, tmp_path):
    uploads = _load_script("uploads_backup.py")
    src = tmp_path / "uploads"
    src.mkdir()
    (src / "doc.txt").write_text("private doc", encoding="utf-8")
    dest = tmp_path / "uploads.tar.gz"
    uploads._archive_uploads(src, dest)
    assert dest.is_file()
    with tarfile.open(dest, "r:gz") as archive:
        names = archive.getnames()
        member = next(n for n in names if n.endswith("doc.txt"))
        assert archive.extractfile(member).read() == b"private doc"

    monkeypatch.delenv("S3_BACKUP_BUCKET", raising=False)
    monkeypatch.setenv("S3_DOCS_BUCKET", "docs-bucket")
    monkeypatch.setenv("AWS_S3_BUCKET", "aws-bucket")
    assert uploads._backup_bucket() == "docs-bucket"
    monkeypatch.setenv("S3_BACKUP_BUCKET", "backup-bucket")
    assert uploads._backup_bucket() == "backup-bucket"


def test_uploads_backup_rejects_missing_directory(monkeypatch, tmp_path, capsys):
    uploads = _load_script("uploads_backup.py")
    monkeypatch.setenv("UPLOADS_DIR", str(tmp_path / "missing"))
    monkeypatch.setenv("S3_BACKUP_BUCKET", "backup-bucket")
    assert asyncio.run(uploads.backup_once()) == 1
    assert "uploads directory does not exist" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# DEPLOY-1/3/4: Compose, env templates, promotion workflow, runbook
# ---------------------------------------------------------------------------

def test_staging_compose_fixes_alert_env_workers_and_uploads_mount():
    compose = _text("docker-compose.prod.yml")
    assert "${ALERT_WEBHOOK_SECRET" not in compose.split("\n  alertmanager:\n", 1)[1]
    alert_block = compose.split("\n  alertmanager:\n", 1)[1].split("\n  prometheus:\n", 1)[0]
    assert "env_file:" in alert_block
    assert "./.env.prod" in alert_block
    assert "$$ALERT_WEBHOOK_SECRET" in alert_block
    assert "--workers $${UVICORN_WORKERS:-2}" in compose
    assert " --workers ${UVICORN" not in compose
    worker_block = compose.split("\n  worker:\n", 1)[1].split("\n  redis:\n", 1)[0]
    assert "uploadsdata:/app/data/uploads" in worker_block


def test_production_compose_is_digest_pinned_and_uses_prod_env():
    compose = _text("docker-compose.production.yml")
    assert "SAYVORS_API_IMAGE:?" in compose
    assert ":staging" not in compose
    assert compose.count("SAYVORS_API_IMAGE:?") >= 2
    assert "./.env.production" in compose
    assert "Caddyfile.production" in compose
    assert "--workers $${UVICORN_WORKERS:-2}" in compose
    alert_block = compose.split("\n  alertmanager:\n", 1)[1].split("\n  prometheus:\n", 1)[0]
    assert "env_file:" in alert_block and "./.env.production" in alert_block
    assert "${ALERT_WEBHOOK_SECRET" not in alert_block
    worker_block = compose.split("\n  worker:\n", 1)[1].split("\n  redis:\n", 1)[0]
    assert "uploadsdata:/app/data/uploads" in worker_block


def test_production_caddy_and_env_template():
    caddy = _text("deploy/Caddyfile.production")
    assert "api.sayvors.com" in caddy
    assert "staging" not in caddy
    assert "/metrics" in caddy and "reverse_proxy api:8000" in caddy

    env = _text("deploy/env.production.example")
    for key in (
        "ENVIRONMENT=production",
        "ADMIN_CONSOLE_URL=https://",
        "CORS_ORIGINS=[\"https://app.sayvors.com\", \"https://admin.sayvors.com\"]",
        "TRUSTED_PROXIES=",
        "DB_MAX_CONNECTIONS=",
        "DATABASE_READER_URL=",
        "S3_BACKUP_BUCKET=",
        "ALERT_WEBHOOK_SECRET=",
        "GOOGLE_PUBSUB_PUSH_AUDIENCE=",
        "UVICORN_WORKERS=",
        "TESTING=false",
    ):
        assert key in env
    staging = _text("deploy/env.prod.example")
    assert "STAGING ONLY" in staging
    assert "deploy/env.production.example" in staging


def test_promote_workflow_shape_and_runbook():
    workflow = _text(".github/workflows/promote-production.yml")
    assert "workflow_dispatch:" in workflow
    assert "environment: production" in workflow
    assert "sha256:" in workflow
    assert "docker buildx imagetools create" in workflow
    assert "test-backend" in workflow and "secrets-scan" in workflow
    # Frontend/admin deploy on Vercel; they must not gate the API image.
    assert "lint-frontend" not in workflow
    assert "check-admin" not in workflow

    runbook = _text("docs/operations/production-deploy.md")
    assert "docker-compose.production.yml" in runbook
    assert "SAYVORS_API_IMAGE" in runbook
    assert "RESTORE_CONFIRM=drop-and-restore" in runbook
    assert "production-later.md" in runbook


def test_ci_workflow_covers_regression_tests_builds_migrations_and_supply_chain():
    ci = _text(".github/workflows/ci.yml")
    # CI gates PRs into staging and the post-merge staging push so the deploy
    # gate can read checks for the actual merge SHA. Development pushes alone
    # do not burn CI minutes.
    assert "pull_request:\n    branches: [staging]" in ci
    assert "push:\n    branches: [staging]" in ci
    assert "branches: [development, staging]" not in ci
    assert "workflow_dispatch:" in ci
    # Python installs come from the lockfile, not loose >= ranges.
    assert "uv sync --frozen --package sayvors-api --extra dev" in ci
    # Empty-DB migration chain check + existing migration guards.
    assert "alembic upgrade head" in ci
    assert "python -m alembic current" in ci
    assert "migration_guard.py" in ci
    # Frontend/admin are deployed on Vercel; GitHub CI/deploy only gate the
    # API image, migrations and supply chain.
    assert "lint-frontend" not in ci
    assert "check-admin" not in ci
    assert "npm test" not in ci
    assert "npm run build" not in ci
    # Secret scanning is a CI check gate.
    assert "secrets-scan:" in ci
    assert "gitleaks detect --no-git" in ci
    # Local-only Playwright E2E must stay out of GH Actions.
    assert "local_e2e" not in ci

    deploy = _text(".github/workflows/deploy-staging.yml")
    assert "needs: ci-gate" in deploy
    gate_block = deploy.split("  ci-gate:\n", 1)[1].split("  build:\n", 1)[0]
    assert "secrets-scan" in gate_block
    assert "lint-frontend" not in gate_block
    assert "check-admin" not in gate_block
    # Image is built in the local daemon first, then pushed. Vulnerability
    # scanning is intentionally run locally by the operator, not in Actions.
    assert "push: false" in deploy
    assert "load: true" in deploy
    assert "trivy-action" not in deploy
    assert "sbom.cdx.json" not in deploy
    assert "trivy-sarif-" not in deploy
    assert deploy.index("build-image") < deploy.index("docker push")

    promote = _text(".github/workflows/promote-production.yml")
    assert "secrets-scan" in promote
    assert "trivy-action" not in promote
    assert "sbom.cdx.json" not in promote

    # Lockfile is regenerated for the real API workspace member and includes
    # the newer connector/browser deps; the empty crawler skeleton is not a
    # uv workspace member that breaks `uv lock`.
    assert 'members = ["services/api"]' in _text("pyproject.toml")
    lock = _text("uv.lock")
    assert 'name = "playwright"' in lock
    assert 'name = "mcp"' in lock

    # Production image also installs from the lockfile, not loose ranges.
    dockerfile = _text("services/api/Dockerfile")
    assert "COPY uv.lock" in dockerfile
    assert "uv export --frozen --package sayvors-api --no-dev --no-emit-project" in dockerfile
    assert "pip install ." not in dockerfile
    assert "!uv.lock" in _text(".dockerignore")
    assert "!pyproject.toml" in _text(".dockerignore")
