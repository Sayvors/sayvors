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

- `monthly-reports` worker (`workers/main.py`): every 6 hours, acts on the
  1st and 2nd of the month only (a deploy on the 1st cannot lose a month),
  generates the previous month for every active Google location, then
  emails each tenant once with a link to `/dashboard/reports`.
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
tickets and posts, and how the report is made.

## API and UI

- `GET /api/v1/reports?channel_id=` - the tenant's archive.
- `POST /api/v1/reports/generate` - build/rebuild one.
- `GET /api/v1/reports/{id}/download` - PDF or HTML.
- Web: `/dashboard/reports` (sidebar "Reports"), bilingual.

## Tests

`tests/test_location_reports.py`: the snapshot from stored sources, an
empty month rendering escaped HTML, idempotent generation, and the
tenant-scoped download (a foreign report id is 404).
