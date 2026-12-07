import asyncio
import csv
import hashlib
import json
import os
import uuid
import zipfile
from datetime import datetime, timezone
from io import BytesIO, StringIO

from fastapi import UploadFile
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...config import settings
from ...database import async_session as _async_session
from ..users.models import User
from .cache import content_hash, set_progress
from .chunker import chunk_text
from .embeddings import canonical_vector, get_embedding_provider
from .models import CrawlPage, CrawlSource, Databank, DataSource, Document, DocumentChunk, IngestJob, ScrapeJob
from .search import hybrid_search
from .schemas import (
    DatabankCreate,
    SearchRequest,
    ScrapeRequest,
)
from ..team.context import tenant_id_of, require_perm, TenantContext, require_perm


async def create_databank(
    body: DatabankCreate, user: User, db: AsyncSession
) -> Databank:
    bank = Databank(
        id=str(uuid.uuid4()),
        user_id=tenant_id_of(user),
        name=body.name,
        description=body.description,
        accent_color=body.accent_color,
    )
    db.add(bank)
    await db.commit()
    await db.refresh(bank)
    return bank


async def list_databanks(
    user: User, db: AsyncSession, limit: int = 20, offset: int = 0
) -> list[Databank]:
    result = await db.execute(
        select(Databank)
        .where(Databank.user_id == tenant_id_of(user))
        .order_by(Databank.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(result.scalars().all())


async def get_databank(
    databank_id: str, user: User, db: AsyncSession
) -> Databank | None:
    result = await db.execute(
        select(Databank).where(
            Databank.id == databank_id, Databank.user_id == tenant_id_of(user)
        )
    )
    return result.scalar_one_or_none()


async def delete_databank(
    databank_id: str, user: User, db: AsyncSession
) -> bool:
    bank = await get_databank(databank_id, user, db)
    if not bank:
        return False

    # Order matters: children before parents (FK constraints).
    # Ingest jobs reference documents, so jobs go first.
    await db.execute(
        IngestJob.__table__.delete().where(IngestJob.databank_id == databank_id)
    )
    await db.execute(
        DocumentChunk.__table__.delete().where(
            DocumentChunk.databank_id == databank_id
        )
    )
    # Crawl pages may reference documents and sources; remove them before
    # documents/sources so FK constraints are satisfied on Postgres.
    source_ids = (
        await db.execute(
            select(CrawlSource.id).where(CrawlSource.databank_id == databank_id)
        )
    ).scalars().all()
    if source_ids:
        await db.execute(
            CrawlPage.__table__.delete().where(CrawlPage.source_id.in_(source_ids))
        )
        await db.execute(
            CrawlSource.__table__.delete().where(CrawlSource.id.in_(source_ids))
        )
    await db.execute(
        Document.__table__.delete().where(Document.databank_id == databank_id)
    )
    await db.execute(
        DataSource.__table__.delete().where(DataSource.databank_id == databank_id)
    )
    await db.execute(
        ScrapeJob.__table__.delete().where(ScrapeJob.databank_id == databank_id)
    )
    await db.delete(bank)
    await db.commit()

    # Remove uploaded files from shared storage (best effort — DB is source
    # of truth). Works for GCS and local alike.
    from ...core.storage import delete_bank

    delete_bank(databank_id)
    return True


# New uploads. `sql` is deliberately absent: it was only ever parsed as text,
# so accepting it implied an execution that never happens. Existing sql
# documents still parse through their stored parser.
UPLOAD_EXTENSIONS = ("pdf", "docx", "txt", "md", "csv", "xlsx")
# A parser runs on attacker-controlled bytes; without a bound one crafted file
# can pin a worker forever.
PARSE_TIMEOUT_SECONDS = 120
# Zip containers (docx/xlsx) are checked BEFORE the library inflates them.
MAX_CONTAINER_UNCOMPRESSED_BYTES = 200 * 1024 * 1024
MAX_CONTAINER_RATIO = 100


def sniff_error(ext: str, content: bytes) -> str | None:
    """Why the bytes do not match the claimed extension, or None if they do.

    The extension allowlist alone let a renamed file reach the wrong parser:
    a PDF named .txt, or a zip named .pdf. Cheap signature checks close that.
    """
    head = content[:1024]
    if ext == "pdf":
        return None if b"%PDF" in head else "not a PDF (missing %PDF header)"
    if ext in ("docx", "xlsx"):
        return (
            None
            if content.startswith(b"PK\x03\x04")
            else f"not a {ext.upper()} (missing zip header)"
        )
    # Text formats: a NUL byte or a known binary signature means it is not
    # text, whatever the name says.
    if b"\x00" in content[:4096]:
        return "looks binary, not text"
    for signature, what in (
        (b"%PDF", "a PDF"),
        (b"PK\x03\x04", "a zip container"),
        (b"MZ", "a Windows executable"),
        (b"\x7fELF", "a Linux executable"),
    ):
        if content.startswith(signature):
            return f"looks like {what}, not text"
    return None


def assert_safe_zip_container(content: bytes, *, label: str) -> None:
    """Reject a zip that expands too far, before any library opens it.

    The row caps in the parsers bound what we READ; this bounds what the zip
    itself can inflate into memory. Raises ValueError with a user-safe message.
    """
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            infos = archive.infolist()
            total = sum(max(0, info.file_size) for info in infos)
            compressed = sum(max(1, info.compress_size) for info in infos)
    except zipfile.BadZipFile as exc:
        raise ValueError(f"{label} is not a valid {label.lower()} archive.") from exc
    if total > MAX_CONTAINER_UNCOMPRESSED_BYTES:
        raise ValueError(
            f"{label} expands to {total // (1024 * 1024)}MB, above the "
            f"{MAX_CONTAINER_UNCOMPRESSED_BYTES // (1024 * 1024)}MB limit."
        )
    if compressed and total / compressed > MAX_CONTAINER_RATIO:
        raise ValueError(f"{label} has a suspicious compression ratio.")


async def upload_document(
    databank_id: str, file: UploadFile, user: User, db: AsyncSession
) -> Document:
    ext = (file.filename or "unknown").rsplit(".", 1)[-1].lower()
    if ext not in UPLOAD_EXTENSIONS:
        raise ValueError(f"Unsupported file type: {ext}")

    max_bytes = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
    content = await file.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise ValueError(f"File too large. Maximum size is {settings.MAX_UPLOAD_SIZE_MB}MB.")
    mismatch = sniff_error(ext, content)
    if mismatch:
        raise ValueError(f"File rejected: {mismatch}.")

    c_hash = hashlib.sha256(content).hexdigest()

    doc = Document(
        id=str(uuid.uuid4()),
        databank_id=databank_id,
        user_id=tenant_id_of(user),
        filename=file.filename or "unnamed",
        source_type="upload",
        file_type=ext,
        size_bytes=len(content),
        status="pending",
        content_hash=c_hash,
    )
    db.add(doc)
    await db.commit()
    await db.refresh(doc)

    # Shared storage (GCS private bucket when configured, else local disk).
    from ...core.storage import put_doc

    put_doc(databank_id, f"{doc.id}.{ext}", content)
    return doc


async def list_documents(
    databank_id: str, user: User, db: AsyncSession, limit: int = 50, offset: int = 0
) -> tuple[list[Document], int]:
    count_result = await db.execute(
        select(func.count()).where(
            Document.databank_id == databank_id, Document.user_id == tenant_id_of(user)
        )
    )
    total = count_result.scalar() or 0

    result = await db.execute(
        select(Document)
        .where(Document.databank_id == databank_id, Document.user_id == tenant_id_of(user))
        .order_by(Document.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(result.scalars().all()), total


async def preview_document(
    databank_id: str,
    doc_id: str,
    user: User,
    db: AsyncSession,
    page: int = 1,
    page_size: int = 25,
) -> dict:
    """Return the actual uploaded content for inspection.

    CSV → structured table (columns + paginated rows).
    Anything else → paginated text chunks as stored.
    """
    bank = await get_databank(databank_id, user, db)
    if not bank:
        raise ValueError("Databank not found")
    result = await db.execute(
        select(Document).where(
            Document.id == doc_id,
            Document.databank_id == databank_id,
            Document.user_id == tenant_id_of(user),
        )
    )
    doc = result.scalar_one_or_none()
    if not doc:
        raise ValueError("Document not found")

    page = max(1, page)
    page_size = min(max(1, page_size), 100)

    if (doc.file_type or "").lower() == "csv":
        from ...core.storage import get_doc

        try:
            content = get_doc(databank_id, f"{doc.id}.{doc.file_type}")
        except FileNotFoundError:
            raise ValueError("Source file missing from storage")
        reader = csv.DictReader(StringIO(content.decode("utf-8", errors="replace")))
        columns = list(reader.fieldnames or [])
        all_rows = [dict(r) for r in reader]
        total = len(all_rows)
        start = (page - 1) * page_size
        return {
            "kind": "table",
            "filename": doc.filename,
            "file_type": doc.file_type,
            "status": doc.status,
            "columns": columns,
            "rows": all_rows[start:start + page_size],
            "total": total,
            "page": page,
            "page_size": page_size,
        }

    count_result = await db.execute(
        select(func.count()).where(DocumentChunk.document_id == doc.id)
    )
    total = count_result.scalar() or 0
    chunks_result = await db.execute(
        select(DocumentChunk.content)
        .where(DocumentChunk.document_id == doc.id)
        .order_by(DocumentChunk.seq)
        .limit(page_size)
        .offset((page - 1) * page_size)
    )
    chunks = [r[0] for r in chunks_result.all()]
    return {
        "kind": "text",
        "filename": doc.filename,
        "file_type": doc.file_type,
        "status": doc.status,
        "chunks": chunks,
        "total": total,
        "page": page,
        "page_size": page_size,
    }


async def delete_document(doc_id: str, user: User, db: AsyncSession) -> bool:
    result = await db.execute(
        select(Document).where(Document.id == doc_id, Document.user_id == tenant_id_of(user))
    )
    doc = result.scalar_one_or_none()
    if not doc:
        return False

    await db.execute(
        DocumentChunk.__table__.delete().where(DocumentChunk.document_id == doc_id)
    )
    await db.execute(
        IngestJob.__table__.delete().where(IngestJob.document_id == doc_id)
    )
    # Crawl pages may reference the ingested document; detach before delete.
    await db.execute(
        CrawlPage.__table__.update()
        .where(CrawlPage.document_id == doc_id)
        .values(document_id=None)
    )
    databank_id = doc.databank_id
    file_type = doc.file_type
    await db.delete(doc)
    await db.commit()

    # Remove the uploaded file from shared storage (best effort).
    from ...core.storage import delete_doc

    delete_doc(databank_id, f"{doc_id}.{file_type}")
    return True


async def create_scrape_job(
    databank_id: str, body: ScrapeRequest, user: User, db: AsyncSession
) -> ScrapeJob:
    job = ScrapeJob(
        id=str(uuid.uuid4()),
        databank_id=databank_id,
        user_id=tenant_id_of(user),
        url=body.url,
        crawl_mode=body.crawl_mode,
        max_pages=body.max_pages,
        status="pending",
    )
    db.add(job)
    await db.commit()
    await db.refresh(job)

    from .jobs import start_worker

    await start_worker()

    return job


async def process_pending(
    databank_id: str, user: User, db: AsyncSession
) -> IngestJob:
    result = await db.execute(
        select(Document).where(
            Document.databank_id == databank_id,
            Document.user_id == tenant_id_of(user),
            Document.status == "pending",
        )
    )
    pending_docs = list(result.scalars().all())
    if not pending_docs:
        raise ValueError("No pending documents to process")

    job = IngestJob(
        id=str(uuid.uuid4()),
        user_id=tenant_id_of(user),
        databank_id=databank_id,
        job_type="upload",
        status="queued",
        progress=0,
    )
    db.add(job)
    await db.flush()

    from ..jobs.service import submit_job
    from ..jobs.types import JobType

    unified = await submit_job(
        db,
        tenant_id=tenant_id_of(user),
        job_type=JobType.rag_ingest.value,
        payload={"ingest_job_id": job.id},
        idempotency_key=f"rag-ingest:{job.id}",
        subject_type="ingest_job",
        subject_id=job.id,
        lane_key=str(databank_id),
    )
    job.job_id = unified.id
    db.add(job)
    await db.commit()
    await db.refresh(job)

    from .jobs import start_worker

    await start_worker()

    return job


async def process_document(doc_id: str, user: User, db: AsyncSession) -> IngestJob:
    result = await db.execute(
        select(Document).where(Document.id == doc_id, Document.user_id == tenant_id_of(user))
    )
    doc = result.scalar_one_or_none()
    if not doc:
        raise ValueError("Document not found")

    job = IngestJob(
        id=str(uuid.uuid4()),
        user_id=tenant_id_of(user),
        databank_id=doc.databank_id,
        document_id=doc.id,
        job_type="upload",
        status="queued",
        progress=0,
    )
    db.add(job)
    await db.flush()

    from ..jobs.service import submit_job
    from ..jobs.types import JobType

    unified = await submit_job(
        db,
        tenant_id=tenant_id_of(user),
        job_type=JobType.rag_ingest.value,
        payload={"ingest_job_id": job.id},
        idempotency_key=f"rag-ingest:{job.id}",
        subject_type="ingest_job",
        subject_id=job.id,
        lane_key=str(doc.databank_id),
    )
    job.job_id = unified.id
    db.add(job)
    await db.commit()
    await db.refresh(job)

    from .jobs import start_worker

    await start_worker()

    return job


async def reindex_databank(databank_id: str, user: User, db: AsyncSession) -> int:
    """Queue a fresh embedding job per completed/failed document.

    Used after switching embedding providers: stale vectors (wrong model
    or dimensionality) are replaced, not piled up (see chunk dedup in jobs).
    Returns the number of jobs queued.
    """
    bank = await get_databank(databank_id, user, db)
    if not bank:
        raise ValueError("Databank not found")

    result = await db.execute(
        select(Document).where(
            Document.databank_id == databank_id,
            Document.user_id == tenant_id_of(user),
            Document.status.in_(["completed", "failed"]),
        )
    )
    docs = list(result.scalars().all())

    from .jobs import enqueue_job, start_worker

    queued = 0
    for doc in docs:
        doc.status = "pending"
        job = IngestJob(
            id=str(uuid.uuid4()),
            user_id=tenant_id_of(user),
            databank_id=databank_id,
            document_id=doc.id,
            job_type="reindex",
            status="queued",
            progress=0,
        )
        db.add(job)
        await db.flush()
        await enqueue_job(str(job.id))
        queued += 1
    await db.commit()
    if queued:
        await start_worker()
    return queued


async def retry_documents(
    databank_id: str, user: User, db: AsyncSession, doc_ids: list[str] | None = None
) -> int:
    """Reset stuck/failed docs to pending and re-queue for processing.

    Targets docs in pending/processing/failed status (stale jobs may have
    died mid-flight). Completed docs are skipped unless explicitly listed.
    Returns the number of docs re-queued.
    """
    from datetime import datetime, timedelta, timezone

    bank = await get_databank(databank_id, user, db)
    if not bank:
        raise ValueError("Databank not found")

    stmt = select(Document).where(
        Document.databank_id == databank_id,
        Document.user_id == tenant_id_of(user),
    )
    if doc_ids:
        stmt = stmt.where(Document.id.in_(doc_ids))
    else:
        stmt = stmt.where(Document.status.in_(["pending", "processing", "failed"]))

    result = await db.execute(stmt)
    docs = list(result.scalars().all())

    from .jobs import enqueue_job, start_worker

    queued = 0
    for doc in docs:
        # Skip healthy completed docs unless explicitly requested
        if not doc_ids and doc.status == "completed":
            continue
        doc.status = "pending"
        job = IngestJob(
            id=str(uuid.uuid4()),
            user_id=tenant_id_of(user),
            databank_id=databank_id,
            document_id=doc.id,
            job_type="reindex",
            status="queued",
            progress=0,
        )
        db.add(job)
        await db.flush()
        await enqueue_job(str(job.id))
        queued += 1
    await db.commit()
    if queued:
        await start_worker()
    return queued


async def list_ingest_jobs(
    user: User, db: AsyncSession, limit: int = 20, offset: int = 0
) -> tuple[list[IngestJob], int]:
    count_result = await db.execute(
        select(func.count()).where(IngestJob.user_id == tenant_id_of(user))
    )
    total = count_result.scalar() or 0

    result = await db.execute(
        select(IngestJob)
        .where(IngestJob.user_id == tenant_id_of(user))
        .order_by(IngestJob.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    return list(result.scalars().all()), total


async def search(
    databank_id: str, body: SearchRequest, user: User, db: AsyncSession
) -> tuple[list[dict], bool]:
    """Hybrid search. Returns (results, degraded).

    degraded=True means no embedding backend was available and results
    are keyword-only — never a 500.
    """
    from .embeddings import embed_query

    query_vector: list[float] | None = None
    query_model: str | None = None
    # Without pgvector there is no comparable stored vector, so calling the
    # provider would only burn tokens. Keyword-only is reported as degraded.
    degraded = not settings.embeddings_enabled
    if settings.embeddings_enabled:
        try:
            query_vector, query_model = await embed_query(body.query)
        except Exception:
            degraded = True

    async with _async_session() as search_db:
        results = await hybrid_search(
            databank_id=databank_id,
            query_vector=query_vector,
            query_text=body.query,
            top_k=body.top_k,
            db=search_db,
            query_model=query_model,
        )
    return results, degraded


async def _parse_document(doc: Document) -> str:
    from .parsers.pdf import parse_pdf
    from .parsers.docx import parse_docx
    from .parsers.xlsx import parse_xlsx
    from .parsers.csv import parse_csv
    from .parsers.sql import parse_sql
    from .parsers.text import parse_text

    parsers = {
        "pdf": parse_pdf,
        "docx": parse_docx,
        "xlsx": parse_xlsx,
        "csv": parse_csv,
        "sql": parse_sql,
        "txt": parse_text,
        "md": parse_text,
    }
    parser = parsers.get(doc.file_type)
    if not parser:
        raise ValueError(f"No parser for file type: {doc.file_type}")

    from ...core.storage import get_doc

    try:
        content = get_doc(doc.databank_id, f"{doc.id}.{doc.file_type}")
    except FileNotFoundError:
        raise FileNotFoundError(f"Document file not found: {doc.id}.{doc.file_type}")

    try:
        return await asyncio.wait_for(
            parser(content), timeout=PARSE_TIMEOUT_SECONDS
        )
    except asyncio.TimeoutError as exc:
        raise ValueError(
            f"Parsing {doc.filename} timed out after {PARSE_TIMEOUT_SECONDS}s."
        ) from exc


def _record_embedding_usage(doc: Document, provider, texts: list[str], vectors: list) -> None:
    """Meter one embedding batch so crawl cost is visible in tenant usage.

    Embedding providers do not return token counts, so tokens are estimated
    from characters (~4 chars/token). This is a metered estimate, not a
    provider-reported number, and is recorded under its own purpose
    (``rag.embed``) so it can never be confused with chat completions.
    """
    from types import SimpleNamespace

    from ..llm.usage import record_usage_event

    estimated = max(1, sum(len(t) // 4 for t in texts))
    req = SimpleNamespace(
        tenant_id=getattr(doc, "user_id", None),
        model_id=getattr(provider, "model_tag", None),
        model=getattr(provider, "model_tag", "") or "",
        purpose="rag.embed",
        channel_id=None,
    )
    resp = SimpleNamespace(
        provider=getattr(provider, "provider", None) or "embedding",
        usage=SimpleNamespace(
            prompt_tokens=estimated,
            completion_tokens=0,
            total_tokens=estimated,
        ),
    )
    record_usage_event(req, resp, 0, status="ok" if vectors else "error")


async def _embed_and_store(
    doc: Document, chunks: list[dict], job: IngestJob
) -> None:
    import logging

    from ...database import async_session

    logger = logging.getLogger(__name__)

    async with async_session() as db:
        # Try embeddings, but fall back to NULL (keyword-only search still works).
        all_vectors: list[list[float] | None] = [None] * len(chunks)
        embedding_model = "none"
        if settings.embeddings_enabled:
            try:
                provider = await get_embedding_provider()
                texts = [c["content"] for c in chunks]
                batch_size = 64
                idx = 0
                for i in range(0, len(texts), batch_size):
                    batch = texts[i : i + batch_size]
                    vectors = await provider.embed(batch, input_type="passage")
                    for v in vectors:
                        all_vectors[idx] = v
                        idx += 1
                    _record_embedding_usage(
                        doc, provider, batch, vectors
                    )
                embedding_model = provider.model_tag
            except Exception as e:
                logger.warning("Embedding failed for doc %s, storing without vectors: %s", doc.id, e)

        db_chunks = []
        for idx, (chunk, vector) in enumerate(zip(chunks, all_vectors)):
            canonical = canonical_vector(vector)
            db_chunk = DocumentChunk(
                id=str(uuid.uuid4()),
                document_id=doc.id,
                databank_id=doc.databank_id,
                content=chunk["content"],
                # The legacy text column stores the same vector as JSON so a
                # rollback to the pre-pgvector search path still works.
                embedding=json.dumps(canonical) if canonical else None,
                embedding_vector=canonical,
                embedding_model=embedding_model,
                seq=idx,
                token_count=chunk["token_count"],
                # Phase B provenance: section trail, lang, source_url, doc_title.
                metadata_=chunk.get("metadata") or None,
            )
            db_chunks.append(db_chunk)

        db.add_all(db_chunks)

        doc.status = "completed"
        doc.chunk_count = len(db_chunks)

        job.progress = 100
        job.stage = "Done"

        await db.commit()


# ── Live database sources ────────────────────────────────

def _source_config(body, password: str | None = None) -> "DbConfig":
    from .connectors import DbConfig, default_port

    return DbConfig(
        db_type=body.db_type,
        host=body.host or "localhost",
        port=body.port or default_port(body.db_type),
        database=body.database,
        username=body.username,
        password=password or body.password or "",
    )


def _config_from_source(source: DataSource) -> "DbConfig":
    from ..channels.service import decrypt_token
    from .connectors import DbConfig

    return DbConfig(
        db_type=source.db_type,
        host=source.host,
        port=source.port,
        database=source.database,
        username=source.username,
        password=decrypt_token(source.password_encrypted or ""),
    )


async def create_source(body, user: User, databank_id: str, db: AsyncSession) -> DataSource:
    from ..channels.service import encrypt_token
    from .connectors import DbConfig, default_port, test_connection

    bank = await get_databank(databank_id, user, db)
    if not bank:
        raise ValueError("Databank not found")

    cfg = DbConfig(
        db_type=body.db_type,
        host=body.host or "localhost",
        port=body.port or default_port(body.db_type),
        database=body.database,
        username=body.username,
        password=body.password or "",
    )
    # Fail fast: never store a connection that doesn't work.
    await test_connection(cfg)

    source = DataSource(
        id=str(uuid.uuid4()),
        databank_id=databank_id,
        user_id=tenant_id_of(user),
        name=body.name,
        db_type=cfg.db_type,
        host=cfg.host,
        port=cfg.port,
        database=cfg.database,
        username=cfg.username,
        password_encrypted=encrypt_token(body.password or ""),
    )
    db.add(source)
    await db.commit()
    await db.refresh(source)
    return source


async def list_sources(databank_id: str, user: User, db: AsyncSession) -> list[DataSource]:
    bank = await get_databank(databank_id, user, db)
    if not bank:
        raise ValueError("Databank not found")
    result = await db.execute(
        select(DataSource)
        .where(DataSource.databank_id == databank_id, DataSource.user_id == tenant_id_of(user))
        .order_by(DataSource.created_at.desc())
    )
    return list(result.scalars().all())


async def get_source(source_id: str, user: User, db: AsyncSession) -> DataSource | None:
    result = await db.execute(
        select(DataSource).where(DataSource.id == source_id, DataSource.user_id == tenant_id_of(user))
    )
    return result.scalar_one_or_none()


async def delete_source(source_id: str, user: User, db: AsyncSession) -> bool:
    source = await get_source(source_id, user, db)
    if not source:
        return False
    await db.delete(source)
    await db.commit()
    return True


async def ingest_query_results(
    source: DataSource, sql: str, name: str | None, limit: int, user: User, db: AsyncSession
) -> Document:
    """Run a read-only query and store the result set as an ingestable document."""
    import hashlib

    from .connectors import MAX_INGEST_ROWS, rows_to_csv, run_query

    cfg = _config_from_source(source)
    capped = max(1, min(limit, MAX_INGEST_ROWS))
    result = await run_query(cfg, sql, limit=capped)

    csv_text = rows_to_csv(result["columns"], result["rows"])
    content = csv_text.encode("utf-8")
    c_hash = hashlib.sha256(content).hexdigest()
    label = (name or "custom query").strip()[:200] or "custom query"

    doc = Document(
        id=str(uuid.uuid4()),
        databank_id=source.databank_id,
        user_id=tenant_id_of(user),
        filename=f"{label} ({result['row_count']} rows).csv",
        source_type="database",
        source_url=f"{cfg.db_type}://{cfg.host}/{cfg.database} • {label}"[:2000],
        file_type="csv",
        size_bytes=len(content),
        status="pending",
        content_hash=c_hash,
    )
    db.add(doc)
    await db.commit()
    await db.refresh(doc)

    from ...core.storage import put_doc

    put_doc(source.databank_id, f"{doc.id}.csv", content)

    return doc
