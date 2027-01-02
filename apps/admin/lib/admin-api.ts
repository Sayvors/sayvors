"use client";

const API = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

// The admin session lives in an httpOnly cookie set by the API
// (POST /api/v1/admin/login). JS can never read it, so there is no token
// storage here — session state is checked via GET /api/v1/admin/me.
// Every request must carry credentials (cross-origin :3001 → :8000) plus
// the X-Requested-With header the API's cookie CSRF check requires.
const ADMIN_HEADERS = { "X-Requested-With": "XMLHttpRequest" };

export async function checkAdminSession(): Promise<boolean> {
  if (typeof window === "undefined") return false;
  try {
    const res = await fetch(`${API}/api/v1/admin/me`, {
      headers: { ...ADMIN_HEADERS },
      credentials: "include",
    });
    return res.ok;
  } catch {
    return false;
  }
}

export async function adminLogin(username: string, password: string): Promise<{ expires_in_minutes: number }> {
  const res = await fetch(`${API}/api/v1/admin/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...ADMIN_HEADERS },
    credentials: "include",
    body: JSON.stringify({ username, password }),
  });
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(extractDetail(text, res.status));
  }
  return res.json();
}

export async function adminLogout(): Promise<void> {
  try {
    await fetch(`${API}/api/v1/admin/logout`, {
      method: "POST",
      headers: { ...ADMIN_HEADERS },
      credentials: "include",
    });
  } catch {
    /* clearing server state is best-effort; the cookie is httpOnly */
  }
}

export async function adminFetch<T = unknown>(path: string, options: RequestInit = {}): Promise<T> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 60000);
  try {
    const res = await fetch(`${API}${path}`, {
      ...options,
      credentials: "include",
      headers: {
        "Content-Type": "application/json",
        ...ADMIN_HEADERS,
        ...(options.headers as Record<string, string>),
      },
      signal: controller.signal,
    });
    if (res.status === 401 || res.status === 403) {
      throw new Error("Admin session expired. Please log in again.");
    }
    if (!res.ok) throw new Error(extractDetail(await res.text().catch(() => ""), res.status));
    if (res.status === 204) return undefined as T;
    return res.json() as Promise<T>;
  } catch (e) {
    if (e instanceof DOMException && e.name === "AbortError") {
      throw new Error("Request timed out. Try again.");
    }
    throw e;
  } finally {
    clearTimeout(timer);
  }
}

function extractDetail(text: string, status: number): string {
  try {
    const data = JSON.parse(text);
    const detail = data?.detail;
    if (typeof detail === "string" && detail) return detail.slice(0, 200);
    // FastAPI validation errors arrive as a list of {loc, msg, type}. Showing
    // "Request failed (422)" hides which field the operator needs to fix.
    if (Array.isArray(detail) && detail.length > 0) {
      const parts = detail.slice(0, 4).map((item: unknown) => {
        const entry = (item ?? {}) as { loc?: unknown; msg?: unknown };
        const loc = Array.isArray(entry.loc)
          ? entry.loc.filter((p) => p !== "body" && p !== "query").join(".")
          : "";
        const msg = typeof entry.msg === "string" ? entry.msg : "Invalid value";
        return loc ? `${loc}: ${msg}` : msg;
      });
      return parts.join("; ").slice(0, 300);
    }
  } catch {
    /* not JSON */
  }
  return `Request failed (${status}).`;
}

// ── Tenant lifecycle (suspend / export / purge) ─────────────────────────

export async function suspendTenant(
  id: string,
  reason?: string,
): Promise<AdminTenantDetail> {
  return adminFetch<AdminTenantDetail>(
    `/api/v1/admin/tenants/${encodeURIComponent(id)}/suspend`,
    { method: "POST", body: JSON.stringify({ reason: reason?.trim() || null }) },
  );
}

export async function reactivateTenant(id: string): Promise<AdminTenantDetail> {
  return adminFetch<AdminTenantDetail>(
    `/api/v1/admin/tenants/${encodeURIComponent(id)}/reactivate`,
    { method: "POST" },
  );
}

export async function purgeTenant(
  id: string,
  confirm: string,
): Promise<{ tenant_id: string; total_rows: number; deleted: Record<string, number> }> {
  return adminFetch(`/api/v1/admin/tenants/${encodeURIComponent(id)}/purge`, {
    method: "POST",
    body: JSON.stringify({ confirm }),
  });
}

/** Download the tenant export as a file. Kept out of adminFetch because the
 *  response is a JSON attachment, not an object we render. */
export async function downloadTenantExport(id: string): Promise<void> {
  const res = await fetch(
    `${API}/api/v1/admin/tenants/${encodeURIComponent(id)}/export`,
    { headers: { ...ADMIN_HEADERS }, credentials: "include" },
  );
  if (res.status === 401 || res.status === 403) {
    throw new Error("Admin session expired. Please log in again.");
  }
  if (!res.ok) {
    throw new Error(extractDetail(await res.text().catch(() => ""), res.status));
  }
  const disposition = res.headers.get("content-disposition") || "";
  const match = /filename="?([^";]+)"?/i.exec(disposition);
  const filename = match?.[1] || `sayvors-tenant-${id}.json`;
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

export async function fetchOverviewStats(window: string): Promise<OverviewStats> {
  return adminFetch<OverviewStats>(`/api/v1/admin/overview/stats?window=${encodeURIComponent(window)}`);
}

export async function fetchLiveStats(minutes: 30 | 60): Promise<LiveStats> {
  return adminFetch<LiveStats>(`/api/v1/admin/overview/stats/live?minutes=${minutes}`);
}

export async function fetchAdminHealth(probe = false): Promise<AdminHealth> {
  return adminFetch<AdminHealth>(
    `/api/v1/admin/health${probe ? "?probe=true" : ""}`,
  );
}

export interface EmailStats {
  days: number;
  outbox: Record<string, number>;
  events: Record<string, number>;
  suppressed: number;
}

export async function fetchEmailStats(days: number): Promise<EmailStats> {
  return adminFetch<EmailStats>(
    `/api/v1/admin/email/stats?days=${encodeURIComponent(String(days))}`,
  );
}

export interface DeadEmail {
  id: string;
  to: string;
  kind: string;
  subject: string;
  attempts: number;
  error: string;
  created_at: string | null;
}

export async function fetchDeadEmails(limit = 50): Promise<DeadEmail[]> {
  const data = await adminFetch<{ emails: DeadEmail[] }>(
    `/api/v1/admin/email/dead?limit=${limit}`,
  );
  return data.emails;
}

/** Requeue dead emails. Omit ids to retry the oldest batch. */
export async function requeueEmails(ids?: string[]): Promise<number> {
  const data = await adminFetch<{ requeued: number }>("/api/v1/admin/email/requeue", {
    method: "POST",
    body: JSON.stringify({ ids: ids ?? null }),
  });
  return data.requeued;
}

export interface EmailCampaign {
  id: string;
  name: string;
  subject: string;
  status: "draft" | "running" | "completed" | "cancelled";
  created_by: string | null;
  total_recipients: number;
  expanded_recipients: number;
  queued: number;
  sent: number;
  failed: number;
  dead: number;
  cancelled: number;
  suppressed: number;
  batch_size: number;
  interval_seconds: number;
  error: string | null;
  created_at: string | null;
  started_at: string | null;
  completed_at: string | null;
  cancelled_at: string | null;
}

export interface CampaignAudienceItem {
  id: string;
  tenant_id: string;
  email: string | null;
  first_name: string | null;
  suppressed: boolean;
}

export interface CampaignVariable {
  key: string;
  label: string;
  example: string;
}

export interface CampaignTemplate {
  id: string;
  name: string;
  description: string;
  subject: string;
  body_html: string;
}

export async function fetchCampaignTemplates(): Promise<{
  items: CampaignTemplate[];
}> {
  return adminFetch<{ items: CampaignTemplate[] }>(
    "/api/v1/admin/email/campaigns/templates",
  );
}

export interface CampaignPreview {
  tenant: { name: string | null; email: string | null };
  subject: string;
  body_html: string;
  text: string | null;
  html: string;
}

export async function fetchCampaignVariables(): Promise<{
  items: CampaignVariable[];
}> {
  return adminFetch<{ items: CampaignVariable[] }>(
    "/api/v1/admin/email/campaigns/variables",
  );
}

export async function previewEmailCampaign(input: {
  subject: string;
  html: string;
  text?: string | null;
}): Promise<CampaignPreview> {
  return adminFetch<CampaignPreview>("/api/v1/admin/email/campaigns/preview", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export interface CampaignAudience {
  eligible: number;
  max_recipients: number;
  items: CampaignAudienceItem[];
}

export interface CampaignRecipient {
  id: string;
  tenant_id: string | null;
  email: string;
  status:
    | "queued"
    | "sending"
    | "sent"
    | "failed"
    | "dead"
    | "cancelled"
    | "suppressed";
  attempts: number;
  error: string | null;
  last_event: string | null;
  last_event_detail: string | null;
  last_event_at: string | null;
  created_at: string | null;
  sent_at: string | null;
}

export interface CampaignRecipients {
  items: CampaignRecipient[];
  total: number;
  counts: Record<string, number>;
}

export async function fetchEmailCampaigns(): Promise<{ items: EmailCampaign[] }> {
  return adminFetch<{ items: EmailCampaign[] }>("/api/v1/admin/email/campaigns");
}

export async function fetchCampaignAudience(
  limit = 50,
  offset = 0,
): Promise<CampaignAudience> {
  return adminFetch<CampaignAudience>(
    `/api/v1/admin/email/campaigns/audience?limit=${limit}&offset=${offset}`,
  );
}

export async function fetchCampaignRecipients(
  id: string,
  status?: string,
  limit = 50,
  offset = 0,
): Promise<CampaignRecipients> {
  const params = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
  });
  if (status) params.set("status", status);
  return adminFetch<CampaignRecipients>(
    `/api/v1/admin/email/campaigns/${encodeURIComponent(id)}/recipients?${params}`,
  );
}

export async function createEmailCampaign(input: {
  name?: string;
  subject: string;
  html: string;
  text?: string | null;
  batch_size?: number;
  interval_seconds?: number;
}): Promise<EmailCampaign> {
  return adminFetch<EmailCampaign>("/api/v1/admin/email/campaigns", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export async function startEmailCampaign(id: string): Promise<EmailCampaign> {
  return adminFetch<EmailCampaign>(
    `/api/v1/admin/email/campaigns/${encodeURIComponent(id)}/start`,
    { method: "POST" },
  );
}

export async function cancelEmailCampaign(id: string): Promise<EmailCampaign> {
  return adminFetch<EmailCampaign>(
    `/api/v1/admin/email/campaigns/${encodeURIComponent(id)}/cancel`,
    { method: "POST" },
  );
}

export interface PurgedAccount {
  id: string;
  email: string;
  first_name: string | null;
  last_name: string | null;
  reason: string;
  status: "pending" | "purged" | "failed";
  error: string | null;
  signed_up_at: string | null;
  purged_at: string | null;
  metadata: Record<string, unknown>;
}

export async function fetchPurgedAccounts(
  limit = 50,
  offset = 0,
  q = "",
): Promise<{ items: PurgedAccount[]; total: number }> {
  const params = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
  });
  if (q.trim()) params.set("q", q.trim());
  return adminFetch<{ items: PurgedAccount[]; total: number }>(
    `/api/v1/admin/purged-accounts?${params}`,
  );
}

export async function runUnverifiedPurge(): Promise<{ purged: number }> {
  return adminFetch<{ purged: number }>("/api/v1/admin/purged-accounts/run", {
    method: "POST",
  });
}

export interface AdminOverview {
  users_total: number;
  users_verified: number;
  signups_last_7d: number;
  connections: number;
  last_synced_at: string | null;
  reviews_total: number;
  posts_total: number;
  posts_by_status: Record<string, number>;
  replies_by_status: Record<string, number>;
  media_by_status: Record<string, number>;
  databanks_total: number;
  documents_total: number;
  outbox_pending: number;
  outbox_failed: number;
  ingest_failed: number;
}

export interface AdminTenant {
  id: string;
  email: string;
  first_name: string | null;
  last_name: string | null;
  email_verified: boolean;
  created_at: string | null;
  last_active_at: string | null;
  has_connection: boolean;
  listing_name: string | null;
  last_synced_at: string | null;
  reviews: number;
  posts: number;
  databanks: number;
  team_members?: number;
  suspended_at?: string | null;
  suspension_reason?: string | null;
}

export interface AdminTenantDetail extends AdminTenant {
  plan?: string;
  ai_credit_cents?: number;
  recent_reviews: {
    id: string;
    rating: number;
    text: string;
    reviewer: string | null;
    sentiment: string;
    replied: boolean;
    created_at: string | null;
  }[];
  recent_posts: {
    id: string;
    title: string;
    status: string;
    created_at: string | null;
  }[];
}

// ── Meta delivery reconciliation ────────────────────────────────────────

export interface DeliveryBucket {
  inbound: number;
  outbound: number;
  outbound_with_id: number;
  outbound_without_id: number;
  sent: number;
  delivered: number;
  read: number;
  failed: number;
  delivery_rate_pct: number | null;
}

export interface DeliveryChannel extends DeliveryBucket {
  channel_id: string;
  name: string;
  platform: string;
  status: string;
}

export interface DeliveryDay extends DeliveryBucket {
  day: string;
}

export interface DeliveryReconciliation {
  days: number;
  window_start: string;
  generated_at: string;
  platforms: string[];
  totals: DeliveryBucket;
  by_channel: DeliveryChannel[];
  daily: DeliveryDay[];
  notes: string[];
}

export async function fetchTenantDelivery(
  id: string,
  days = 30,
): Promise<DeliveryReconciliation> {
  return adminFetch<DeliveryReconciliation>(
    `/api/v1/admin/tenants/${encodeURIComponent(id)}/delivery?days=${days}`,
  );
}

// ── Tenant purchase requests ────────────────────────────────────────────

export interface AdminBillingRequest {
  id: string;
  tenant_id: string;
  email: string | null;
  kind: "messages" | "channels" | "ai_credit" | "plan";
  amount: number | null;
  plan_slug: string | null;
  note: string | null;
  status: "pending" | "approved" | "rejected";
  reviewed_by: string | null;
  reviewed_at: string | null;
  decision_note: string | null;
  created_at: string;
}

export async function fetchBillingRequests(
  status: "pending" | "approved" | "rejected" | "all" = "pending",
): Promise<AdminBillingRequest[]> {
  const qs = status === "all" ? "" : `?status=${status}`;
  const data = await adminFetch<{ items?: AdminBillingRequest[] }>(
    `/api/v1/admin/requests${qs}`,
  );
  return data?.items ?? [];
}

export async function decideBillingRequest(
  id: string,
  approve: boolean,
  note?: string,
): Promise<AdminBillingRequest> {
  return adminFetch<AdminBillingRequest>(
    `/api/v1/admin/requests/${encodeURIComponent(id)}/${approve ? "approve" : "reject"}`,
    { method: "POST", body: JSON.stringify({ note: note?.trim() || null }) },
  );
}

export interface EnterpriseRecipient {
  id: string;
  email: string;
  created_by: string | null;
  created_at: string | null;
}

export interface EnterpriseRecipientList {
  items: EnterpriseRecipient[];
  max_recipients: number;
}

export async function fetchEnterpriseRecipients(): Promise<EnterpriseRecipientList> {
  return adminFetch<EnterpriseRecipientList>("/api/v1/admin/billing/enterprise-recipients");
}

export async function addEnterpriseRecipient(email: string): Promise<EnterpriseRecipient> {
  return adminFetch<EnterpriseRecipient>("/api/v1/admin/billing/enterprise-recipients", {
    method: "POST",
    body: JSON.stringify({ email: email.trim() }),
  });
}

export async function removeEnterpriseRecipient(id: string): Promise<void> {
  await adminFetch<void>(
    `/api/v1/admin/billing/enterprise-recipients/${encodeURIComponent(id)}`,
    { method: "DELETE" },
  );
}

export interface ConfigHealthItem {
  key: string;
  ok: boolean;
  hint: string;
}

export interface ConfigHealthGroup {
  group: string;
  items: ConfigHealthItem[];
}

export interface ConfigHealth {
  checked_at: string;
  groups: ConfigHealthGroup[];
}

export async function fetchConfigHealth(): Promise<ConfigHealth> {
  return adminFetch<ConfigHealth>("/api/v1/admin/config-health");
}

export interface GoogleReadinessAlert {
  level: "critical" | "warning" | "info";
  key: string;
  message: string;
}

export interface GoogleReadiness {
  checked_at: string;
  config: {
    oauth_configured: boolean;
    redirect_configured: boolean;
    places_key_configured: boolean;
  };
  channels: {
    total: number;
    active: number;
    inactive: number;
    with_tokens: number;
    active_without_tokens: number;
    accounts: number;
    missing_verification_record: number;
    by_status: Record<string, number>;
  };
  verifications: {
    by_status: Record<string, number>;
    awaiting: number;
    verified: number;
    failed: number;
    stale_pending: number;
  };
  alerts: GoogleReadinessAlert[];
}

export async function fetchGoogleReadiness(): Promise<GoogleReadiness> {
  return adminFetch<GoogleReadiness>("/api/v1/admin/google-readiness");
}

export interface BudgetAlarm {
  tenant_id: string;
  email: string | null;
  plan_slug: string;
  plan_name: string;
  balance_cents: number;
  held_cents: number;
  total_cents: number;
  status: "low" | "empty" | "debt";
}

export async function fetchBudgetAlarms(
  status: "low" | "empty" | "debt" | "all" = "all",
  limit = 50,
  offset = 0,
): Promise<{ items: BudgetAlarm[]; total: number }> {
  const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  if (status !== "all") params.set("status", status);
  return adminFetch<{ items: BudgetAlarm[]; total: number }>(
    `/api/v1/admin/billing/budget-alarms?${params.toString()}`,
  );
}

export interface FinanceRow {
  tenant_id: string;
  email: string | null;
  month: string;
  plan_slug: string | null;
  plan_name: string | null;
  plan_price_cents: number;
  extra_cost_cents: number;
  billed_cents: number;
  credits_used_cents: number;
  actual_cost_micro: number;
  /** Cash received this month (auto, from purchased terms). */
  payments_cents: number;
  /** Revenue earned this month (term amount prorated by days). */
  recognized_cents: number;
  collected_cents: number;
  status: "unpaid" | "paid" | "partial";
  adjustments: Record<string, unknown>;
  note: string | null;
}

export interface FinanceResponse {
  month: string;
  items: FinanceRow[];
  total: number;
  totals: {
    expected_revenue_cents: number;
    collected_cents: number;
    payments_cents: number;
    recognized_cents: number;
    infra_cost_micro: number;
    margin_micro: number;
    unpaid_count: number;
  };
}

export async function fetchFinancials(
  month: string,
  limit = 50,
  offset = 0,
): Promise<FinanceResponse> {
  const params = new URLSearchParams({ month, limit: String(limit), offset: String(offset) });
  return adminFetch<FinanceResponse>(`/api/v1/admin/financials?${params.toString()}`);
}

export async function patchFinance(
  tenantId: string,
  month: string,
  body: { status?: string; collected_cents?: number; adjustments?: Record<string, unknown>; note?: string },
): Promise<FinanceRow> {
  return adminFetch<FinanceRow>(
    `/api/v1/admin/financials/${encodeURIComponent(tenantId)}?month=${encodeURIComponent(month)}`,
    { method: "PATCH", body: JSON.stringify(body) },
  );
}

export interface AdminNotificationItem {
  id: string;
  kind: string;
  severity: string;
  title: string;
  body: string | null;
  href: string | null;
  read: boolean;
  created_at: string | null;
}

export async function fetchAdminNotifications(
  unread = false,
  limit = 50,
): Promise<{ items: AdminNotificationItem[]; unread_count: number }> {
  const params = new URLSearchParams({ limit: String(limit) });
  if (unread) params.set("unread", "true");
  return adminFetch<{ items: AdminNotificationItem[]; unread_count: number }>(
    `/api/v1/admin/notifications?${params.toString()}`,
  );
}

export async function markAdminNotificationRead(id: string): Promise<{ marked: number }> {
  return adminFetch<{ marked: number }>(`/api/v1/admin/notifications/${id}/read`, { method: "POST" });
}

export async function markAllAdminNotificationsRead(): Promise<{ marked: number }> {
  return adminFetch<{ marked: number }>("/api/v1/admin/notifications/read-all", { method: "POST" });
}

/** Collapse repeated identical notifications, keeping the newest of each. */
export async function cleanAdminNotifications(): Promise<{ removed: number }> {
  return adminFetch<{ removed: number }>("/api/v1/admin/notifications/cleanup", {
    method: "POST",
  });
}

export interface PlatformStats {
  platform: string;
  label: string;
  connected: number;
  connected_total: number;
  messages: number;
  messages_in: number;
  messages_out: number;
}

export interface OverviewTotals {
  users: number;
  tenants: number;
  businesses: number;
  reviews: number;
  messages: number;
  posts: number;
}

export interface OverviewWindowDelta {
  users: number;
  tenants: number;
  businesses: number;
  reviews: number;
  messages: number;
  messages_in: number;
  messages_out: number;
  ai_replies: number;
  posts: number;
}

export interface OverviewLast24h {
  users: number;
  reviews: number;
  messages: number;
  messages_in: number;
  messages_out: number;
  ai_replies: number;
}

export interface OverviewStats {
  window: string;
  window_start: string | null;
  generated_at: string | null;
  totals: OverviewTotals;
  window_delta: OverviewWindowDelta;
  last_24h: OverviewLast24h;
  platforms: PlatformStats[];
}

export interface LiveStats {
  minutes: number;
  generated_at: string | null;
  messages: number;
  messages_in: number;
  messages_out: number;
  ai_replies: number;
  new_users: number;
  new_reviews: number;
  businesses_connected: number;
  businesses_disconnected: number;
  active_platforms: number;
  top_platform: string | null;
}

export interface HealthService {
  name: string;
  kind: string;
  ok: boolean;
  latency_ms: number;
  detail: string;
  enabled: boolean;
  key_source: string;
}

export interface HealthFailure {
  source: string;
  type: string;
  message: string;
  at: string | null;
}

export interface AdminHealth {
  status: string;
  checked_at: string | null;
  uptime_seconds: number;
  probe: boolean;
  services: HealthService[];
  recent_failures: HealthFailure[];
}

// ── Database backups ────────────────────────────────────────────────────

export interface BackupConfig {
  enabled: boolean;
  interval_hours: number;
  bucket: string;
  region: string;
  last_run_at: string | null;
  next_run_at: string | null;
}

export interface BackupObjectVersion {
  version_id: string;
  is_latest: boolean;
  size_bytes: number;
  last_modified: string | null;
}

export interface BackupObject {
  key: string;
  versions: BackupObjectVersion[];
  latest_size_bytes: number | null;
  latest_modified: string | null;
  run_id: string | null;
  status: string | null;
  trigger: string | null;
  run_started_at: string | null;
  error: string | null;
}

export interface BackupList {
  config: BackupConfig;
  objects: BackupObject[];
}

export async function fetchBackupConfig(): Promise<BackupConfig> {
  return adminFetch<BackupConfig>("/api/v1/admin/backups/config");
}

export async function saveBackupConfig(input: {
  enabled: boolean;
  interval_hours: number;
  bucket?: string;
  region?: string;
}): Promise<BackupConfig> {
  return adminFetch<BackupConfig>("/api/v1/admin/backups/config", {
    method: "PUT",
    body: JSON.stringify(input),
  });
}

export async function triggerBackup(): Promise<{ id: string; status: string; backup_key: string | null }> {
  return adminFetch("/api/v1/admin/backups/run", { method: "POST" });
}

export async function fetchBackups(): Promise<BackupList> {
  return adminFetch<BackupList>("/api/v1/admin/backups");
}

export async function deleteBackup(
  key: string,
  versionId?: string,
): Promise<{ key: string; deleted_versions: number }> {
  const params = new URLSearchParams({ key });
  if (versionId) params.set("version_id", versionId);
  return adminFetch(`/api/v1/admin/backups?${params.toString()}`, { method: "DELETE" });
}

// ── Retention policy + archive runs ──────────────────────────────────────

export interface RetentionPolicy {
  review_log_days: number;
  connect_event_days: number;
  backup_lead_days: number;
  archive_enabled: boolean;
  last_run_at: string | null;
}

export interface RetentionRun {
  id: string;
  kind: string;
  action: string;
  status: string;
  s3_key: string | null;
  rows: number;
  size_bytes: number | null;
  error: string | null;
  trigger_type: string;
  started_at: string;
  finished_at: string | null;
}

export const RETENTION_KINDS = [
  { value: "review_generation", label: "Review generation logs" },
  { value: "connect_progress", label: "Google connect progress" },
] as const;

export type RetentionKind = (typeof RETENTION_KINDS)[number]["value"];

export async function fetchRetentionPolicy(): Promise<RetentionPolicy> {
  return adminFetch<RetentionPolicy>("/api/v1/admin/retention/config");
}

export async function saveRetentionPolicy(input: Omit<RetentionPolicy, "last_run_at">): Promise<RetentionPolicy> {
  return adminFetch<RetentionPolicy>("/api/v1/admin/retention/config", {
    method: "PUT",
    body: JSON.stringify(input),
  });
}

export async function backupRetentionNow(kind: RetentionKind): Promise<{ kind: string; status: string }> {
  const params = new URLSearchParams({ kind });
  return adminFetch(`/api/v1/admin/retention/backup-now?${params.toString()}`, { method: "POST" });
}

export async function cleanRetentionNow(kind: RetentionKind): Promise<{ kind: string; deleted: number }> {
  const params = new URLSearchParams({ kind });
  return adminFetch(`/api/v1/admin/retention/clean-now?${params.toString()}`, { method: "POST" });
}

export async function fetchRetentionRuns(): Promise<RetentionRun[]> {
  return adminFetch<RetentionRun[]>("/api/v1/admin/retention/runs");
}

export async function downloadBackup(key: string, versionId?: string): Promise<string> {
  const params = new URLSearchParams({ key });
  if (versionId) params.set("version_id", versionId);
  const data = await adminFetch<{ url: string }>(`/api/v1/admin/backups/download?${params.toString()}`);
  return data.url.startsWith("http") ? data.url : `${API}${data.url}`;
}

/** Fetch a backup object through the admin-authenticated GCS proxy. */
export async function fetchBackupBlob(key: string, versionId?: string): Promise<Blob> {
  const url = await downloadBackup(key, versionId);
  const res = await fetch(url, {
    credentials: "include",
    headers: { ...ADMIN_HEADERS },
  });
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(extractDetail(text, res.status));
  }
  return res.blob();
}

export type BenchmarkWindowDays = 30 | 60 | 90 | 365;

export interface BenchmarkConfig {
  refresh_hours: number;
  retention_days: number;
  place_cache_enabled: boolean;
  max_saved_places: number;
  review_window_days: BenchmarkWindowDays;
  review_window_options: BenchmarkWindowDays[];
  max_reviews_per_place: number;
  /** Retired full-history controls; read-only context, no longer change fetches. */
  review_history_mode: string;
  full_history_batch: number;
  updated_at: string | null;
  capacity_warning?: string | null;
}

export async function fetchBenchmarkConfig(): Promise<BenchmarkConfig> {
  return adminFetch<BenchmarkConfig>("/api/v1/admin/benchmark/config");
}

export async function saveBenchmarkConfig(
  input: Partial<Pick<BenchmarkConfig, "refresh_hours" | "retention_days" | "place_cache_enabled" | "max_reviews_per_place" | "review_window_days">>,
): Promise<BenchmarkConfig> {
  return adminFetch<BenchmarkConfig>("/api/v1/admin/benchmark/config", {
    method: "PUT",
    body: JSON.stringify(input),
  });
}

export interface MetaFailedEvent {
  id: string;
  status: "dead" | "ambiguous";
  event_type: string;
  provider: string | null;
  tenant_id: string | null;
  external_asset_id: string | null;
  external_event_id: string | null;
  occurred_at: string | null;
  attempts: number;
  last_error: string | null;
  created_at: string | null;
}

export interface AdminAuditRequest {
  id: string;
  delivery_id: string | null;
  event: string;
  name: string;
  email: string;
  mobile: string;
  locale: string;
  place_id: string | null;
  no_business_yet: boolean;
  gmaps_link: string | null;
  source_page: string | null;
  source_user_agent: string | null;
  source_ip: string | null;
  status: string;
  received_at: string | null;
  created_at: string | null;
  business_name: string | null;
  attempts: number;
  next_attempt_at: string | null;
  started_at: string | null;
  completed_at: string | null;
  last_error: string | null;
  report_generated_at: string | null;
  emailed_at: string | null;
  email_status: string;
  email_error: string | null;
  has_report: boolean;
  score: number | null;
  grade: string | null;
  report_source: string | null;
  pdf_renderer: string | null;
}

export async function fetchAuditRequests(
  limit = 50,
  offset = 0,
  q = "",
  status = "",
): Promise<{ items: AdminAuditRequest[]; total: number; limit: number; offset: number }> {
  const params = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
  });
  if (q.trim()) params.set("q", q.trim());
  if (status.trim()) params.set("status", status.trim());
  return adminFetch<{ items: AdminAuditRequest[]; total: number; limit: number; offset: number }>(
    `/api/v1/admin/audit-requests?${params.toString()}`,
  );
}

export async function runAuditRequest(id: string): Promise<AdminAuditRequest> {
  return adminFetch<AdminAuditRequest>(
    `/api/v1/admin/audit-requests/${encodeURIComponent(id)}/run`,
    { method: "POST", body: JSON.stringify({}) },
  );
}

export async function resendAuditReport(
  id: string,
): Promise<AdminAuditRequest & { email_queued: boolean }> {
  return adminFetch<AdminAuditRequest & { email_queued: boolean }>(
    `/api/v1/admin/audit-requests/${encodeURIComponent(id)}/resend`,
    { method: "POST", body: JSON.stringify({}) },
  );
}

export async function downloadAuditReport(id: string): Promise<void> {
  const res = await fetch(
    `${API}/api/v1/admin/audit-requests/${encodeURIComponent(id)}/report`,
    { headers: { ...ADMIN_HEADERS }, credentials: "include" },
  );
  if (res.status === 401 || res.status === 403) {
    throw new Error("Admin session expired. Please log in again.");
  }
  if (!res.ok) {
    throw new Error(extractDetail(await res.text().catch(() => ""), res.status));
  }
  const disposition = res.headers.get("content-disposition") || "";
  const match = /filename="?([^";]+)"?/i.exec(disposition);
  const filename = match?.[1] || `sayvors-audit-${id}.pdf`;
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

export async function fetchMetaFailedEvents(
  status?: "dead" | "ambiguous",
  limit = 50,
): Promise<MetaFailedEvent[]> {
  const params = new URLSearchParams({ limit: String(limit) });
  if (status) params.set("status", status);
  const data = await adminFetch<{ events: MetaFailedEvent[] }>(
    `/api/v1/admin/meta/events?${params.toString()}`,
  );
  return data.events;
}

export async function replayMetaEvents(
  ids?: string[],
  limit = 20,
): Promise<{ replayed: number; event_ids: string[]; skipped: number }> {
  return adminFetch<{ replayed: number; event_ids: string[]; skipped: number }>(
    "/api/v1/admin/meta/events/replay",
    {
      method: "POST",
      body: JSON.stringify({ ids: ids ?? null, limit }),
    },
  );
}
