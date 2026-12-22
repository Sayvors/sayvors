FROM python:3.11-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Compilers and headers stay in this stage. The runtime image gets only the
# shared libraries it needs, so build-essential never ships to production.
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential libpq-dev \
 && rm -rf /var/lib/apt/lists/*

# Build context is the REPO ROOT (see deploy-staging.yml): the API imports
# integrations/channels/embedsocial.py from the repo root at runtime.
# Install from the committed uv.lock (not loose >= ranges) so the image runs
# the exact dependency versions CI tested.
COPY pyproject.toml ./pyproject.toml
COPY uv.lock ./uv.lock
COPY services/api/pyproject.toml ./services/api/pyproject.toml
COPY services/api/app/ ./services/api/app/
RUN python -m venv /venv \
 && /venv/bin/pip install --upgrade pip "uv==0.12.10" \
 && /venv/bin/uv export --frozen --package sayvors-api --no-dev --no-emit-project --output-file /tmp/requirements.txt \
 && /venv/bin/pip uninstall -y uv \
 && /venv/bin/pip install -r /tmp/requirements.txt

FROM python:3.11-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/venv/bin:$PATH"

WORKDIR /app

# Runtime libraries only: libpq for asyncpg, curl for the healthcheck, ffmpeg
# for Edge-tier voice conversion, postgresql-client for pg_dump/pg_restore
# (admin console backups). No build-essential, no headers.
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 curl ffmpeg postgresql-client fonts-noto-core \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --gid 10001 appuser \
 && useradd --uid 10001 --gid appuser --create-home appuser

COPY --from=builder /venv /venv

# PDF rendering for monthly reports (modules/reports/pdf.py). The headless
# shell is far smaller than the full browser; if it is ever missing the report
# is still complete as HTML, so this is an enhancement, not a requirement.
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN /venv/bin/python -m playwright install --with-deps --only-shell chromium \
 && chmod -R a+rX /ms-playwright
COPY services/api/alembic/ ./alembic/
COPY services/api/alembic.ini ./
COPY --chown=appuser:appuser integrations/ ./integrations/
COPY --chown=appuser:appuser services/api/app/ ./app/
# Ops/backfill scripts are part of the runtime image so a deploy can run them
# without copying files into a live container (e.g. the trial-credit backfill).
COPY --chown=appuser:appuser services/api/scripts/ ./scripts/

# Named volumes inherit this ownership on first creation. An existing volume
# may need a one-time `chown -R 10001:10001 /app/data/uploads` on the host.
RUN mkdir -p /app/data/uploads /app/data/models && chown -R appuser:appuser /app/data

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD curl -f http://localhost:8000/readyz || exit 1

CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
