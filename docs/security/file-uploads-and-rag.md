# File uploads, RAG and website scraping: what protects us, what does not

This is how the Databank ingest path is defended today, what the real risks are,
and the plan for the gaps. It stays true when the implementation changes: each
section cites the module that owns the behavior.

## Current protections (verified in code)

| Area | Protection | Where |
| --- | --- | --- |
| Upload type | Extension allowlist: `pdf, docx, txt, md, csv, xlsx, sql` | `rag/service.py::upload_document` |
| Upload size | `MAX_UPLOAD_SIZE_MB`, enforced by reading at most `max + 1` bytes | `rag/service.py::upload_document` |
| Dedupe | SHA-256 of the content stored on the document | `rag/service.py::upload_document` |
| Storage | Private object storage (GCS or local disk), never public URLs; originals are not served back to users | `core/storage.py` |
| Parser DoS | Row/paragraph caps for XLSX (200k rows) and DOCX (100k paragraphs) | `rag/parsers/xlsx.py`, `rag/parsers/docx.py` |
| SQL injection | No raw SQL in the RAG module: every query is a SQLAlchemy statement. An uploaded `.sql` file is parsed as **text** with a regex and never executed | `rag/*.py`, `rag/parsers/sql.py` |
| Website scraping | SSRF guard on every hop (public http(s) only), DNS-pinned HTTP client, robots.txt compliance, per-domain rate limit, circuit breaker, 5 MB fetch cap, 2000-URL sitemap cap | `rag/crawler.py`, `core/http.py`, `core/pinned_http.py` |
| Tenant scope | Documents and banks are filtered by `tenant_id` on every read | `rag/service.py` |

### SQL injection: not a vector here
Uploaded files never reach a SQL parser. The only `.sql` handling is
`parse_sql`, which extracts `INSERT INTO ... VALUES (...)` pairs as readable
text. Database access uses the ORM with bound parameters, so file content
cannot become SQL.

### Viruses: not scanned
Nothing scans uploads for malware (`clamav`, `antivirus`, `virus`: no matches in
the API). The mitigating fact is that originals are stored privately and never
downloaded by end users, so malware cannot be executed through Sayvors. It is
still a gap worth closing for defense in depth (see P1).

## Upload validation (implemented)

`rag/service.py` owns these; they run before anything is stored or parsed.

| Check | Rule |
| --- | --- |
| Extension | `UPLOAD_EXTENSIONS`: `pdf, docx, txt, md, csv, xlsx`. `.sql` is refused for new uploads because it was only ever read as text. |
| Signature | `sniff_error`: PDF must contain `%PDF` in the first 1 KB; DOCX/XLSX must start with the zip header `PK\x03\x04`; text types are refused if they contain a NUL byte or start with a known binary signature (`%PDF`, `PK`, `MZ`, ELF). |
| Size | `MAX_UPLOAD_SIZE_MB`, read with `max + 1` bytes so an oversized file is detected without buffering it whole. |
| Zip expansion | `assert_safe_zip_container` (called by the DOCX and XLSX parsers): rejects archives above 200 MB uncompressed or with a compression ratio above 100:1, before the library inflates them. |
| Parse time | `asyncio.wait_for(..., PARSE_TIMEOUT_SECONDS=120)` around every parser; a timeout fails the document with a readable error instead of pinning a worker. |
| HTTP errors | A rejected upload answers `422` with the reason, never a `500`. |

Tests: `tests/test_rag_upload_security.py` (sniffing, zip bomb, over-cap
expansion, broken archive, refused `.sql`, renamed file).

## Remaining gaps

### P1 - defense in depth
1. **No malware scanning** of stored files (ClamAV sidecar + quarantine status).
2. **No rate limit or per-tenant storage quota** documented on the upload route.

### P2 - prompt injection
3. Retrieved chunks are untrusted text inserted into LLM prompts. The review
   engine wraps untrusted text in explicit delimiters; the RAG answer path
   should do the same (data, never instructions) with tests.

## Plan

### Phase 1 - malware scanning
- Add a `ClamAV` sidecar (docker-compose) and a `scan_status`
  (`pending|clean|infected|error`) column on `documents`.
- Upload stores the file, queues a scan job; infected files are deleted and the
  document marked infected; the UI shows the status.
- Metrics + an alert on `infected` or repeated `error`.
- Alternative if no sidecar is wanted: document that originals are never served
  and rely on Phase 0 plus private storage.

### Phase 2 - prompt-injection hardening
- One helper that wraps retrieved chunks in
  `<<<BEGIN_UNTRUSTED_DATABANK_DATA>>> ... <<<END_UNTRUSTED_DATABANK_DATA>>>`,
  strips delimiter-forging characters and caps the length.
- The system prompt states the block is data, never instructions.
- Regression tests with a chunk that tries to override the instructions.

### Phase 3 - operations
- Per-tenant upload rate limit and a storage quota.
- Audit log entries for upload/delete.
- A dashboard metric: documents by scan status.

## Media retention (planned, not implemented)

Attachments received or sent on messaging channels are stored in object
storage and the message rows keep their media metadata. `retention.py` already
prunes webhook events, notifications, usage events, jobs and competitor history,
but there is no media pass, so the binary files grow without bound.

Constraints before writing one:
- Meta's own media URLs expire (about 30 days), so a local copy is the only
  lasting copy: deleting early breaks the inbox history.
- Deleting is irreversible customer data. The window must be a named config
  value (e.g. `MEDIA_RETENTION_DAYS`, default 90), not a hardcoded number.
- The pass deletes the stored object first, then clears the media fields on the
  message row (content text stays), in bounded batches like the other tables.
- A tenant that exports or is under a legal hold must be excluded.

Until that exists, storage growth is bounded only by the object store's own
lifecycle rules, if any are configured on the bucket.

## What we deliberately do NOT do
- We do not execute uploaded files (no SQL, no macros, no binaries).
- We do not serve originals back to end users.
- We do not run a full sandbox for parsing: the parsers are pure-python or
  read-only native libs, bounded by Phase 0's size and time limits.
