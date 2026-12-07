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

## Real gaps, by severity

### P0 - cheap to close, real DoS/crash risk
1. **No content sniffing.** A `.txt` that is really a PDF (or an executable)
   reaches the wrong parser because only the extension is checked.
2. **ZIP decompression is unbounded.** DOCX/XLSX are zip containers: the row
   caps bound what we *read*, not what the library *inflates*. A small file can
   expand to gigabytes in memory.
3. **PDF parsing has no timeout.** `pypdfium2` runs on attacker-controlled bytes
   inside the request path; a pathological PDF can hang a worker.
4. **`.sql` in the allowlist** implies we execute it; we only read it as text.

### P1 - defense in depth
5. **No malware scanning** of stored files (ClamAV sidecar + quarantine status).
6. **No rate limit or per-tenant storage quota** documented on the upload route.

### P2 - prompt injection
7. Retrieved chunks are untrusted text inserted into LLM prompts. The review
   engine wraps untrusted text in explicit delimiters; the RAG answer path
   should do the same (data, never instructions) with tests.

## Plan

### Phase 0 - harden the upload path (no new services)
- Sniff the first bytes against the claimed extension
  (`pdf: %PDF`, `docx/xlsx: PK\x03\x04`, text types: valid UTF-8) and reject a
  mismatch with a 422.
- Before parsing a zip container, sum `ZipInfo.file_size` and reject above a cap
  (e.g. 200 MB) or when the compression ratio is absurd (> 100:1).
- Run each parser with an `asyncio.wait_for` timeout; a timeout marks the
  document `failed` with a clear error instead of hanging.
- Remove `sql` from the allowlist unless a real data-import need exists.
- Tests: renamed PDF, zip bomb, timeout, allowed types.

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

## What we deliberately do NOT do
- We do not execute uploaded files (no SQL, no macros, no binaries).
- We do not serve originals back to end users.
- We do not run a full sandbox for parsing: the parsers are pure-python or
  read-only native libs, bounded by Phase 0's size and time limits.
