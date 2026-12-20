# MCP chart rendering and artifacts

`sayvors_create_chart` renders deterministic server-side PNG charts so any MCP
client (Muse, ChatGPT, Claude, Gemini, Siri shortcuts, generic clients) can
show visuals without depending on MCP Apps HTML support or inventing numbers.

## Invariants

1. **Read-only MCP tool.** It requires `sayvors:read`, is audited in
   `mcp_tool_calls`, obeys the MCP plan-access gate, per-credential rate limits
   and `channel_scope`. It never posts, sends, publishes or calls a provider.
2. **Deterministic house style.** Pillow renders a 1200×750 PNG (2×
   supersampled) with bundled DejaVu Sans fonts, the Sayvors palette, clear
   cards and a source/as-of footer. The model cannot supply HTML, CSS, JS,
   fonts or remote image URLs. Supported chart types: line, bar, horizontal /
   stacked bar, area, scatter, pie, donut, heatmap and KPI; `auto` selects by
   data shape.
3. **Authoritative or bounded data.** Curated datasets reuse the same tenant-
   scoped queries/semantics as existing read tools (`google_performance`,
   `reviews_over_time`, `review_sentiment`, `tickets_by_status`,
   `location_comparison`, `local_rank_grid`). `reviews_over_time` reads live
   `review_insights` rows with the same filters as `sayvors_reviews_summary`
   (not lagging daily rollups) so chart totals match text totals.
   `google_performance` treats missing sync days as gaps (`None`) rather than
   zeros and includes a synced-through / pending-sync note.
   `location_comparison` marks unverified locations (`(unverified)` + count in
   subtitle); an all-unranked rank-grid run explains keyword/status/grid/failed
   points instead of returning an opaque empty heatmap error. Ad-hoc data is
   validated and bounded (≤500 points/labels, ≤12 series, ≤25 bar categories,
   ≤500 scatter points, ≤30×20 heatmap cells). Empty/unsupported data returns
   readable text and no image. The model never gets raw SQL.
4. **Deliver multiple forms.** The MCP result carries `TextContent` (caption,
   data table, dashboard link, provenance, signed URL) plus `ImageContent`
   (`image/png`); `structuredContent` carries chart metadata and values. Direct
   Python callers receive `ImageText` (a `str` subclass with `.images` and
   `.structured_content`).
5. **Private stored artifacts.** PNG bytes go to the private docs storage
   backend under a tenant-scoped bucket/filename; metadata lives in
   `mcp_chart_artifacts` (migration `20261231295000`). No public bucket and no
   raw chart bytes in the database. Artifact URLs are HMAC-signed with an
   expiry and served by `GET /api/v1/mcp/charts/{id}.png`; tampered/expired
   signatures return 403, missing/expired artifacts 404/410. Inline image
   delivery still works if storage is unavailable.
6. **Bounded growth.** Default TTL is 30 days (`MCP_CHART_ARTIFACT_TTL_DAYS`),
   per-tenant active cap is 1000 (`MCP_CHART_MAX_PER_TENANT`); over the cap the
   tool still returns the inline image without storing. `retention.py`
   `cleanup_mcp_chart_artifacts` deletes expired rows/files in bounded batches;
   tenant purge removes chart files for that workspace.
7. **Automatic visualization.** Server instructions, skills and the tool
   description tell every model to call the tool automatically for trends,
   comparisons, distributions and rankings even when the user did not ask for
   a chart; never draw ASCII or invent values, and skip single numbers/plain
   lists. Rendering spends no Sayvors AI credits; the connector uses its own
   model tokens.
8. **Privacy.** Curated datasets never include customer contact details;
   ad-hoc chart data is whatever the model already received from Sayvors tools
   (masked where those tools mask). Chart artifact metadata is included in
   tenant export/purge through the standard `tenant_id` tables.
