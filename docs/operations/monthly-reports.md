# Monthly location reports

How the per-location monthly report is generated, stored, delivered and
read. Implementation: `app/modules/reports/`.

## What it is

One report per Google location per month: profile health with the fix
list, reviews (count, average, reply rate, sentiment), messaging (volume,
conversations answered, median first response, followers), the month's
rank grid, tickets opened/resolved/open/overdue, and posts published.

The `location_reports` row is the archive: it stores the rendered file
keys (HTML always, PDF when a browser is available) **and the snapshot the
numbers came from**, so a report stays truthful after the data changes.
`(channel_id, month)` is unique - regenerating replaces the same row.

## How it runs

- `monthly-reports` worker (`workers/main.py`) is the automation: it polls
  every 6 hours, acts on the **1st and 2nd of the month only** (a deploy on
  the 1st cannot lose a month), generates the full **previous calendar month**
  for every active Google location, then emails each tenant once with a link
  to `/dashboard/reports` **and the report PDF(s) attached**. It is calendar
  month-based, not a rolling 30 days from signup.
- The email is queued through the durable email outbox with an idempotency
  key per tenant/month; attachments are stored on the outbox row
  (`email_outbox.attachments`, Resend base64 format) so retries send the same
  bytes. Bounded: at most 5 PDFs / 15 MB raw per email; extra locations stay
  linked in the dashboard. If Chromium was unavailable (HTML-only report) the
  email still sends without an attachment.
- Idempotent: a rerun reuses ready rows and never re-emails a sent one.
- On demand: `POST /api/v1/reports/generate` with `{channel_id, month}`.

## Rendering

- HTML is built by plain string templating (`render.py`), escaped, and is
  the complete report by itself.
- The report speaks the tenant's language: `users.language` starting with
  `ar` renders the document `dir="rtl"` with Arabic labels (the language is
  part of the stored snapshot).
- PDF uses headless Chromium through Playwright (`pdf.py`). It is
  **best effort**: the API image installs the Chromium headless shell and
  Arabic-capable fonts (`fonts-noto-core`); if a deployment lacks them the
  tenant still gets the HTML download and the log says why - a report never
  fails because of the browser.

## Storage

Private object storage through `core.storage.put_doc`, bucket
`reports-<tenant_id>`, key `<channel_id>/<yyyy-mm>/report.{html,pdf}`.
Downloads are served only by the authenticated, tenant-scoped endpoint
`GET /api/v1/reports/{id}/download` - never a public URL.

## The document

Page 1 is the whole answer: the Sayvors mark, the branch and month, four
hero facts (profile health, reviews with average, reply rate, messages), a
plain-language summary sentence per source, and the top fixes. A reader who
stops after one page still knows their month.

Page 2 and on are the details: response health, sentiment, Maps visibility,
the competitor comparison (**How you compare**: your location against up to
five saved benchmark places - rating/total reviews from the last stored
Google snapshot before month end, reviews this month and reply rate from the
stored monthly summary), tickets and posts, and how the report is made. The
competitor section is omitted when the tenant saved no benchmark places, so a
report with no competitors stays one honest page. The same section rides each
location page of the portfolio PDF.

Per-location figures are filtered to that location's `channel_id` (reviews of
other branches no longer leak into a branch report).

## API and UI

- `GET /api/v1/reports?channel_id=` - the tenant's archive (every version,
  newest first, each with its page-1 headline numbers).
- `POST /api/v1/reports/generate` - build ONE version for a month; the
  optional `language` (`en|ar`) overrides the tenant's setting. Regenerating
  never overwrites: it adds version N+1, so history can be compared.
- `GET /api/v1/reports/{id}/download[?inline=true]` - the stored PDF (or
  HTML), as an attachment or inline for the dialog viewer.
- `GET /api/v1/reports/{id}/preview` - page 1 as a PNG (pypdfium2), the card
  thumbnail; 404 when the report is HTML-only.
- `DELETE /api/v1/reports/{id}` - delete one version and its stored files.
- Web: `/dashboard/reports` - Sayvors-branded cards with the real first-page
  preview, version badge, Google mark, KPI chips, a Preview dialog (inline
  document), Download and a two-step Delete. Bilingual.

## Tests

`tests/test_location_reports.py`: the snapshot from stored sources, an
empty month rendering escaped HTML, idempotent generation, the competitor
section from stored benchmark rows, the monthly worker attaching the PDF and
emailing once, and the tenant-scoped download (a foreign report id is 404).
`tests/test_email_outbox.py`: attachments queued and delivered to Resend.
