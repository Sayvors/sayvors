"use client";

import { useCallback, useEffect, useState } from "react";

import { apiFetch } from "@/lib/api-rag";
import { useI18n } from "@/lib/i18n/I18nProvider";
import { scopeShortLabel } from "@/lib/mcp-scopes";

/**
 * Settings -> Connections: personal MCP tokens.
 *
 * One token per connector (ChatGPT, Claude, Gemini, Siri shortcut...). The
 * value is shown exactly once, right after creation, because only its hash is
 * stored; revoking takes effect immediately. Connections default to read-only
 * and sensitive scopes (drafts/writes/publish requests) always require
 * approval in Sayvors.
 */

interface McpToken {
  id: string;
  name: string;
  prefix: string;
  scopes: string[];
  channel_scope?: string[];
  created_at: string | null;
  last_used_at: string | null;
  revoked_at: string | null;
}

interface CreatedToken extends McpToken {
  token: string;
  mcp_url: string;
  auto_pilot?: boolean;
}

interface OAuthConnection {
  id: string;
  client_id: string;
  client_name: string;
  scopes: string[];
  channel_scope?: string[];
  created_at: string | null;
  last_used_at: string | null;
  expires_at: string | null;
}

interface ScopeChannel {
  id: string;
  name: string;
  platform: string;
  status: string;
}

interface McpAccessState {
  active: boolean;
  reason: string;
  message: string;
}

interface McpUsageCredential {
  kind: string;
  credential_id: string | null;
  label: string;
  prefix: string | null;
  scopes: string[];
  status: string;
  created_at: string | null;
  last_used_at: string | null;
  calls: number;
  ok: number;
  denied: number;
  errors: number;
  avg_duration_ms: number;
  last_call_at: string | null;
}

interface McpUsage {
  window_days: number;
  summary: {
    calls: number;
    ok: number;
    denied: number;
    errors: number;
    avg_duration_ms: number;
    last_call_at: string | null;
  };
  credentials: McpUsageCredential[];
  by_tool: {
    tool_name: string;
    calls: number;
    ok: number;
    failed: number;
    avg_duration_ms: number;
  }[];
}

const AUTOPILOT_FEATURES = [
  { key: "review_replies", labelKey: "featureReviewReplies", hintKey: "featureReviewRepliesHint" },
  { key: "social_replies", labelKey: "featureSocialReplies", hintKey: "featureSocialRepliesHint" },
  { key: "review_requests", labelKey: "featureReviewRequests", hintKey: "featureReviewRequestsHint" },
  { key: "posts_media", labelKey: "featurePostsMedia", hintKey: "featurePostsMediaHint" },
  { key: "google_profile", labelKey: "featureGoogleProfile", hintKey: "featureGoogleProfileHint" },
  { key: "action_links", labelKey: "featureActionLinks", hintKey: "featureActionLinksHint" },
  { key: "competitor_refresh", labelKey: "featureCompetitorRefresh", hintKey: "featureCompetitorRefreshHint" },
  { key: "reports", labelKey: "featureReports", hintKey: "featureReportsHint" },
  { key: "local_rank_scans", labelKey: "featureLocalRankScans", hintKey: "featureLocalRankScansHint" },
  { key: "ai_visibility_scans", labelKey: "featureAiVisibilityScans", hintKey: "featureAiVisibilityScansHint" },
] as const;

const ALL_FEATURE_KEYS = AUTOPILOT_FEATURES.map((feature) => feature.key);

const COPY = {
  en: {
    title: "AI connections (MCP)",
    sub: "Connect ChatGPT, Claude, Gemini, Siri or any MCP client to your business data. Read-only by default: tools can analyse, never change anything without your approval in Sayvors.",
    nameLabel: "Connection name",
    namePh: "e.g. ChatGPT",
    allowDrafts: "Allow preparing drafts",
    allowDraftsHint:
      "Adds the sayvors:draft scope: the assistant can prepare drafts and approval requests in Sayvors.",
    allowWrite: "Allow ticket actions",
    allowWriteHint:
      "Adds the sayvors:write scope: open, assign and resolve support tickets, and cancel pending drafts.",
    allowPublish: "Allow publish requests",
    allowPublishHint:
      "Adds the sayvors:publish scope: the assistant can REQUEST sends/publishes. Each one still requires your approval in Sayvors before anything runs.",
    createAutoPilot: "Grant all permissions + turn on Auto Pilot",
    createAutoPilotHint:
      "Shortcut for this new connection: grants all four scopes (read, drafts, ticket actions, publish requests) and turns on every Workspace MCP Auto Pilot area. Workspace Auto Pilot settings apply to all connections.",
    scopesLabel: "Permissions for this new connection",
    scopeLabel: "Locations & channels this connection can access",
    scopeHint:
      "Leave all unchecked to allow every location. Select specific locations to restrict this connection to them — every MCP tool and card is then limited to those branches.",
    scopeAll: "All locations",
    scopeSelected: "{n} selected",
    scopeLoadFail: "Could not load locations.",
    tokenScopeLine: "Locations: {value}",
    autoPilotTitle: "Workspace MCP Auto Pilot",
    autoPilotHint:
      "Workspace-wide setting for every connection: choose which MCP action areas may run without manual approval. Unchecked areas still create approval requests in Sayvors; reads and drafts are unchanged.",
    autoPilotTurnOnAll: "Turn on all",
    autoPilotTurnOffAll: "Turn off all",
    autoPilotOn:
      "Auto Pilot is ON — all action areas execute without manual approval.",
    autoPilotOff:
      "Auto Pilot is OFF — every executable MCP request waits for your approval in Sayvors.",
    autoPilotPartial:
      "Auto Pilot is PARTIAL — {n} of {total} action areas execute without manual approval.",
    featureReviewReplies: "Review replies",
    featureReviewRepliesHint: "Publish, edit, delete and batch-publish review replies.",
    featureSocialReplies: "Social replies & moderation",
    featureSocialRepliesHint: "Reply, moderate and send DM replies on social channels.",
    featureReviewRequests: "Review requests",
    featureReviewRequestsHint: "Send review request messages to customers.",
    featurePostsMedia: "Posts & media",
    featurePostsMediaHint: "Publish/update/delete posts and add/delete Google media.",
    featureGoogleProfile: "Google profile & Guard",
    featureGoogleProfileHint: "Hours, location details, services, open status and Guard restores.",
    featureActionLinks: "Google action links",
    featureActionLinksHint: "Create, update and delete Google action links.",
    featureCompetitorRefresh: "Competitor monitoring",
    featureCompetitorRefreshHint: "Refresh saved Google Places competitor peers.",
    featureReports: "Reports",
    featureReportsHint: "Generate and send monthly reports.",
    featureLocalRankScans: "Local rank scans",
    featureLocalRankScansHint: "Run paid geo-grid rank scans for a location and keyword.",
    featureAiVisibilityScans: "AI visibility scans",
    featureAiVisibilityScansHint: "Run AI-visibility research for a location and prompt.",
    autoPilotLoadFail: "Could not load the MCP Auto Pilot setting.",
    autoPilotSaveFail: "Could not update MCP Auto Pilot.",
    usageTitle: "MCP usage",
    usageSub: "Last 30 days across every connection in this workspace.",
    usageCalls: "Calls",
    usageErrors: "Errors",
    usageDenied: "Denied",
    usageFailed: "Failed",
    usageAvg: "Avg latency",
    usageEmpty: "No MCP calls recorded in this window yet.",
    usageLoadFail: "Could not load MCP usage.",
    usageConnection: "Connection",
    usageTopTools: "Top tools",
    usageLastCall: "Last call",
    create: "Create connection",
    newConnection: "New connection",
    configure: "Configure",
    hide: "Hide",
    creating: "Creating…",
    tokenOnce: "Copy this now - it is shown once and never again.",
    copy: "Copy",
    copied: "Copied",
    url: "MCP server URL",
    empty: "No connections yet.",
    revoke: "Revoke",
    reallyRevoke: "Really revoke?",
    cancel: "Cancel",
    active: "Active",
    revoked: "Revoked",
    never: "never",
    lastUsed: "last used {when}",
    created: "created {when}",
    loadFail: "Could not load the connections.",
    createFail: "Could not create the connection.",
    revokeFail: "Could not revoke it.",
    accessInactiveTitle: "MCP is paused while your plan is inactive",
    accessTrialEnded:
      "The free trial for this workspace has ended. MCP connections are paused until you choose a plan.",
    accessExpired:
      "The Sayvors plan for this workspace has expired. MCP connections are paused until you renew.",
    accessInactive:
      "This workspace has no active Sayvors plan. MCP connections are paused until you renew.",
    accessInactiveLink: "View plans",
    howTitle: "How to connect",
    how1: "Create a connection and copy its token.",
    how2: "In your AI client, add an MCP server with the URL above and the token as the bearer credential.",
    how3: "Ask it about your reviews, locations, tickets or reports - it can read, not act.",
    museNoteTitle: "Meta Muse",
    museNote: "Copy this prompt and send it to Muse. It gives Muse the endpoint URL, this connection's token, and Bearer authentication as one setup — no auth option to choose.",
    copyMusePrompt: "Copy Muse prompt",
    connectedTitle: "Connected AI apps (OAuth)",
    connectedSub: "Apps you authorized with Sayvors sign-in. Disconnecting stops their access immediately.",
    connectedEmpty: "No apps connected with OAuth yet.",
    disconnect: "Disconnect",
    reallyDisconnect: "Really disconnect?",
    connectedOn: "connected {when}",
    connectionsLoadFail: "Could not load connected apps.",
    disconnectFail: "Could not disconnect the app.",
  },
  ar: {
    title: "اتصالات الذكاء الاصطناعي (MCP)",
    sub: "اربط ChatGPT أو Claude أو Gemini أو Siri أو أي عميل MCP ببيانات نشاطك. للقراءة فقط افتراضياً: تحلّل الأدوات البيانات ولا تغيّر شيئاً دون موافقتك في Sayvors.",
    nameLabel: "اسم الاتصال",
    namePh: "مثال: ChatGPT",
    allowDrafts: "السماح بإعداد المسودات",
    allowDraftsHint:
      "يضيف صلاحية sayvors:draft: يمكن للمساعد إعداد مسودات وطلبات موافقة داخل Sayvors.",
    allowWrite: "السماح بإجراءات التذاكر",
    allowWriteHint:
      "يضيف صلاحية sayvors:write: فتح التذاكر وتعيينها وحلها، وإلغاء المسودات المعلّقة.",
    allowPublish: "السماح بطلبات النشر",
    allowPublishHint:
      "يضيف صلاحية sayvors:publish: يمكن للمساعد طلب الإرسال/النشر فقط. كل طلب يحتاج موافقتك في Sayvors قبل التنفيذ.",
    createAutoPilot: "منح كل الصلاحيات + تفعيل الطيار الآلي",
    createAutoPilotHint:
      "اختصار لهذا الاتصال الجديد: يمنح الصلاحيات الأربع (القراءة والمسودات وإجراءات التذاكر وطلبات النشر) ويفعّل كل مناطق الطيار الآلي لـ MCP في مساحة العمل. إعدادات الطيار الآلي تنطبق على جميع الاتصالات.",
    scopesLabel: "صلاحيات هذا الاتصال الجديد",
    scopeLabel: "المواقع والقنوات التي يمكن لهذا الاتصال الوصول إليها",
    scopeHint:
      "اتركها كلها غير محددة للسماح بجميع المواقع. اختر مواقع محددة لحصر هذا الاتصال بها — ستُقيَّد جميع أدوات MCP والبطاقات بهذه الفروع.",
    scopeAll: "جميع المواقع",
    scopeSelected: "{n} محدد",
    scopeLoadFail: "تعذّر تحميل المواقع.",
    tokenScopeLine: "المواقع: {value}",
    autoPilotTitle: "الطيار الآلي لـ MCP لمساحة العمل",
    autoPilotHint:
      "إعداد على مستوى مساحة العمل لكل الاتصالات: اختر مناطق إجراءات MCP التي تعمل دون موافقة يدوية. المناطق غير المحددة تنشئ طلبات موافقة في Sayvors؛ القراءة والمسودات لا تتغير.",
    autoPilotTurnOnAll: "تفعيل الكل",
    autoPilotTurnOffAll: "إيقاف الكل",
    autoPilotOn:
      "الطيار الآلي مفعّل — كل مناطق الإجراءات تُنفّذ دون موافقة يدوية.",
    autoPilotOff:
      "الطيار الآلي متوقف — كل طلب MCP قابل للتنفيذ ينتظر موافقتك في Sayvors.",
    autoPilotPartial:
      "الطيار الآلي جزئي — {n} من {total} مناطق إجراءات تُنفّذ دون موافقة يدوية.",
    featureReviewReplies: "الردود على التقييمات",
    featureReviewRepliesHint: "نشر وتعديل وحذف ونشر الردود على التقييمات دفعة واحدة.",
    featureSocialReplies: "ردود وإدارة المحادثات الاجتماعية",
    featureSocialRepliesHint: "الرد والإشراف وإرسال ردود الرسائل على القنوات الاجتماعية.",
    featureReviewRequests: "طلبات التقييم",
    featureReviewRequestsHint: "إرسال رسائل طلب التقييم للعملاء.",
    featurePostsMedia: "المنشورات والوسائط",
    featurePostsMediaHint: "نشر وتحديث وحذف المنشورات وإضافة/حذف وسائط Google.",
    featureGoogleProfile: "ملف Google والحارس",
    featureGoogleProfileHint: "الساعات وتفاصيل الموقع والخدمات وحالة الفتح واستعادة الحارس.",
    featureActionLinks: "روابط إجراءات Google",
    featureActionLinksHint: "إنشاء وتحديث وحذف روابط إجراءات Google.",
    featureCompetitorRefresh: "مراقبة المنافسين",
    featureCompetitorRefreshHint: "تحديث المنافسين المحفوظين من Google Places.",
    featureReports: "التقارير",
    featureReportsHint: "إنشاء وإرسال التقارير الشهرية.",
    featureLocalRankScans: "فحوصات الترتيب المحلي",
    featureLocalRankScansHint: "تشغيل فحوصات شبكة الترتيب الجغرافي لموقع وكلمة مفتاحية.",
    featureAiVisibilityScans: "فحوصات الظهور في AI",
    featureAiVisibilityScansHint: "تشغيل بحث الظهور في AI لموقع ومطالبة محددة.",
    autoPilotLoadFail: "تعذّر تحميل إعداد الطيار الآلي لـ MCP.",
    autoPilotSaveFail: "تعذّر تحديث الطيار الآلي لـ MCP.",
    usageTitle: "استخدام MCP",
    usageSub: "آخر 30 يوماً عبر جميع الاتصالات في مساحة العمل.",
    usageCalls: "الاستدعاءات",
    usageErrors: "الأخطاء",
    usageDenied: "المرفوضة",
    usageFailed: "فشل",
    usageAvg: "متوسط الاستجابة",
    usageEmpty: "لا توجد استدعاءات MCP مسجّلة في هذه الفترة بعد.",
    usageLoadFail: "تعذّر تحميل استخدام MCP.",
    usageConnection: "الاتصال",
    usageTopTools: "الأدوات الأكثر استخداماً",
    usageLastCall: "آخر استدعاء",
    create: "إنشاء اتصال",
    creating: "جارٍ الإنشاء…",
    newConnection: "اتصال جديد",
    configure: "إعداد",
    hide: "إخفاء",
    tokenOnce: "انسخه الآن — يُعرض مرة واحدة ولا يعود.",
    copy: "نسخ",
    copied: "تم النسخ",
    url: "عنوان خادم MCP",
    empty: "لا اتصالات بعد.",
    revoke: "إبطال",
    reallyRevoke: "إبطال فعلاً؟",
    cancel: "إلغاء",
    active: "نشط",
    revoked: "مُبطل",
    never: "أبداً",
    lastUsed: "آخر استخدام {when}",
    created: "أُنشئ {when}",
    loadFail: "تعذّر تحميل الاتصالات.",
    createFail: "تعذّر إنشاء الاتصال.",
    revokeFail: "تعذّر إبطاله.",
    accessInactiveTitle: "MCP متوقف مؤقتاً لأن خطة مساحة العمل غير نشطة",
    accessTrialEnded:
      "انتهت الفترة التجريبية المجانية لمساحة العمل هذه. اتصالات MCP متوقفة مؤقتاً حتى تختار خطة.",
    accessExpired:
      "انتهت خطة Sayvors لمساحة العمل هذه. اتصالات MCP متوقفة مؤقتاً حتى تجدد الاشتراك.",
    accessInactive:
      "لا توجد خطة Sayvors نشطة لمساحة العمل هذه. اتصالات MCP متوقفة مؤقتاً حتى تجدد الاشتراك.",
    accessInactiveLink: "عرض الخطط",
    howTitle: "كيف تربط",
    how1: "أنشئ اتصالاً وانسخ رمزه.",
    how2: "في تطبيق الذكاء الاصطناعي أضف خادم MCP بالعنوان أعلاه والرمز كاعتماد Bearer.",
    how3: "اسأله عن تقييماتك أو مواقعك أو تذاكرك أو تقاريرك — يقرأ ولا ينفّذ.",
    museNoteTitle: "Meta Muse",
    museNote: "انسخ هذا الطلب وأرسله إلى Muse. يتضمن رابط الخادم ورمز هذا الاتصال ومصادقة Bearer كإعداد واحد — دون اختيار طريقة مصادقة.",
    copyMusePrompt: "نسخ طلب Muse",
    connectedTitle: "تطبيقات الذكاء الاصطناعي المرتبطة (OAuth)",
    connectedSub: "التطبيقات التي فوضتها عبر تسجيل الدخول إلى Sayvors. الفصل يوقف وصولها فوراً.",
    connectedEmpty: "لا توجد تطبيقات مرتبطة عبر OAuth بعد.",
    disconnect: "فصل",
    reallyDisconnect: "فصل فعلاً؟",
    connectedOn: "ارتبط {when}",
    connectionsLoadFail: "تعذّر تحميل التطبيقات المرتبطة.",
    disconnectFail: "تعذّر فصل التطبيق.",
  },
};

function when(value: string | null, fallback: string): string {
  if (!value) return fallback;
  return new Date(value).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

/** The exact setup Muse needs. One endpoint, one Bearer token, no choice to
 *  make: Muse creates the custom connector from this and tests it. */
function musePrompt(mcpUrl: string, token: string): string {
  return [
    "Add Sayvors as a custom connector in Muse.",
    `Endpoint URL (remote MCP server, Streamable HTTP): ${mcpUrl}`,
    `Authentication: Bearer token in the Authorization header — use this exact token: ${token}`,
    "Create and connect it with this URL and Bearer authentication, save it as Sayvors, and test it now. Do not ask me to choose another authentication type.",
  ].join("\n");
}

export default function McpConnections() {
  const { locale } = useI18n();
  const copy = COPY[locale === "ar" ? "ar" : "en"];
  const [rows, setRows] = useState<McpToken[] | null>(null);
  const [name, setName] = useState("");
  const [allowDrafts, setAllowDrafts] = useState(false);
  const [allowWrite, setAllowWrite] = useState(false);
  const [allowPublish, setAllowPublish] = useState(false);
  const [createAutoPilot, setCreateAutoPilot] = useState(false);
  const [created, setCreated] = useState<CreatedToken | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [autoPilotOpen, setAutoPilotOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmId, setConfirmId] = useState<string | null>(null);
  const [copied, setCopied] = useState<string | null>(null);
  const [connections, setConnections] = useState<OAuthConnection[] | null>(null);
  const [confirmConnId, setConfirmConnId] = useState<string | null>(null);
  const [connectionsError, setConnectionsError] = useState<string | null>(null);
  const [autoFeatures, setAutoFeatures] = useState<string[]>([]);
  const [settingsLoading, setSettingsLoading] = useState(true);
  const [settingsBusy, setSettingsBusy] = useState(false);
  const [settingsError, setSettingsError] = useState<string | null>(null);
  const [usage, setUsage] = useState<McpUsage | null>(null);
  const [usageLoading, setUsageLoading] = useState(true);
  const [usageError, setUsageError] = useState<string | null>(null);
  const [scopeOptions, setScopeOptions] = useState<ScopeChannel[]>([]);
  const [scopeIds, setScopeIds] = useState<string[]>([]);
  const [scopeLoading, setScopeLoading] = useState(true);
  const [scopeError, setScopeError] = useState<string | null>(null);
  const [access, setAccess] = useState<McpAccessState | null>(null);
  const autoApprove =
    ALL_FEATURE_KEYS.length > 0 && autoFeatures.length === ALL_FEATURE_KEYS.length;
  const autoPartial = autoFeatures.length > 0 && !autoApprove;
  const planInactive = access?.active === false;
  const inactiveMessage =
    access?.reason === "trial_ended"
      ? copy.accessTrialEnded
      : access?.reason === "plan_expired" || access?.reason === "canceled"
        ? copy.accessExpired
        : copy.accessInactive;

  const load = useCallback(async () => {
    try {
      const data = await apiFetch("/api/v1/mcp/tokens");
      setRows(data as McpToken[]);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : copy.loadFail);
      setRows([]);
    }
  }, [copy.loadFail]);

  const loadConnections = useCallback(async () => {
    try {
      const data = await apiFetch("/api/v1/mcp/oauth/connections");
      setConnections(data as OAuthConnection[]);
      setConnectionsError(null);
    } catch (e) {
      setConnectionsError(
        e instanceof Error ? e.message : copy.connectionsLoadFail,
      );
      setConnections([]);
    }
  }, [copy.connectionsLoadFail]);

  const normalizeFeatures = (data: {
    auto_approve_actions?: boolean;
    auto_approve_features?: string[];
  }): string[] => {
    const raw = Array.isArray(data.auto_approve_features)
      ? data.auto_approve_features
      : data.auto_approve_actions
        ? ALL_FEATURE_KEYS
        : [];
    const selected = new Set(raw);
    return ALL_FEATURE_KEYS.filter((key) => selected.has(key));
  };

  const loadSettings = useCallback(async () => {
    setSettingsLoading(true);
    try {
      const data = (await apiFetch("/api/v1/mcp/settings")) as {
        auto_approve_actions: boolean;
        auto_approve_features?: string[];
      };
      setAutoFeatures(normalizeFeatures(data));
      setSettingsError(null);
    } catch (e) {
      setSettingsError(
        e instanceof Error ? e.message : copy.autoPilotLoadFail,
      );
    } finally {
      setSettingsLoading(false);
    }
  }, [copy.autoPilotLoadFail]);

  const loadUsage = useCallback(async () => {
    setUsageLoading(true);
    try {
      const data = (await apiFetch("/api/v1/mcp/usage?days=30")) as McpUsage;
      setUsage(data);
      setUsageError(null);
    } catch (e) {
      setUsageError(e instanceof Error ? e.message : copy.usageLoadFail);
    } finally {
      setUsageLoading(false);
    }
  }, [copy.usageLoadFail]);

  const loadScopeOptions = useCallback(async () => {
    setScopeLoading(true);
    try {
      const data = (await apiFetch("/api/v1/mcp/scope-options")) as {
        channels?: ScopeChannel[];
      };
      setScopeOptions(Array.isArray(data.channels) ? data.channels : []);
      setScopeError(null);
    } catch (e) {
      setScopeError(e instanceof Error ? e.message : copy.scopeLoadFail);
      setScopeOptions([]);
    } finally {
      setScopeLoading(false);
    }
  }, [copy.scopeLoadFail]);

  const loadAccess = useCallback(async () => {
    try {
      const data = (await apiFetch("/api/v1/mcp/access")) as McpAccessState;
      setAccess(data);
    } catch {
      // Display-only hint; every MCP endpoint enforces plan access server-side.
      setAccess(null);
    }
  }, []);

  useEffect(() => {
    void load();
    void loadConnections();
    void loadSettings();
    void loadUsage();
    void loadScopeOptions();
    void loadAccess();
  }, [load, loadConnections, loadSettings, loadUsage, loadScopeOptions, loadAccess]);

  const channelLabel = (id: string): string =>
    scopeOptions.find((channel) => channel.id === id)?.name || id;

  const scopeText = (scope?: string[]): string =>
    scope && scope.length
      ? scope.map(channelLabel).join(", ")
      : copy.scopeAll;

  const saveFeatures = async (next: string[]) => {
    if (settingsBusy) return;
    const previous = autoFeatures;
    setAutoFeatures(next);
    setSettingsBusy(true);
    setSettingsError(null);
    try {
      const out = (await apiFetch("/api/v1/mcp/settings", {
        method: "PUT",
        body: JSON.stringify({
          auto_approve_actions: next.length === ALL_FEATURE_KEYS.length,
          auto_approve_features: next,
        }),
      })) as { auto_approve_actions: boolean; auto_approve_features?: string[] };
      setAutoFeatures(normalizeFeatures(out));
    } catch (e) {
      setAutoFeatures(previous);
      setSettingsError(
        e instanceof Error ? e.message : copy.autoPilotSaveFail,
      );
    } finally {
      setSettingsBusy(false);
    }
  };

  const toggleFeature = (key: string, checked: boolean) => {
    const next = new Set(autoFeatures);
    if (checked) next.add(key);
    else next.delete(key);
    void saveFeatures(ALL_FEATURE_KEYS.filter((item) => next.has(item)));
  };

  useEffect(() => {
    if (!confirmId) return;
    const id = window.setTimeout(() => setConfirmId(null), 4000);
    return () => window.clearTimeout(id);
  }, [confirmId]);

  useEffect(() => {
    if (!createOpen) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !busy) setCreateOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [createOpen, busy]);

  useEffect(() => {
    if (!confirmConnId) return;
    const id = window.setTimeout(() => setConfirmConnId(null), 4000);
    return () => window.clearTimeout(id);
  }, [confirmConnId]);

  const disconnectConnection = async (id: string) => {
    if (confirmConnId !== id) {
      setConfirmConnId(id);
      return;
    }
    setConfirmConnId(null);
    try {
      await apiFetch(`/api/v1/mcp/oauth/connections/${encodeURIComponent(id)}`, {
        method: "DELETE",
      });
      await loadConnections();
    } catch (e) {
      setConnectionsError(
        e instanceof Error ? e.message : copy.disconnectFail,
      );
    }
  };

  const create = async () => {
    if (!name.trim() || busy || planInactive) return;
    setBusy(true);
    setError(null);
    try {
      const scopes = ["sayvors:read"];
      if (allowDrafts || createAutoPilot) scopes.push("sayvors:draft");
      if (allowWrite || createAutoPilot) scopes.push("sayvors:write");
      if (allowPublish || createAutoPilot) scopes.push("sayvors:publish");
      const payload: {
        name: string;
        scopes?: string[];
        channel_scope?: string[];
        auto_pilot?: boolean;
      } = { name: name.trim() };
      if (scopes.length > 1 || createAutoPilot) payload.scopes = scopes;
      if (scopeIds.length > 0) payload.channel_scope = scopeIds;
      if (createAutoPilot) payload.auto_pilot = true;
      const out = (await apiFetch("/api/v1/mcp/tokens", {
        method: "POST",
        body: JSON.stringify(payload),
      })) as CreatedToken;
      setCreated(out);
      if (out.auto_pilot) setAutoFeatures([...ALL_FEATURE_KEYS]);
      setName("");
      setAllowDrafts(false);
      setAllowWrite(false);
      setAllowPublish(false);
      setCreateAutoPilot(false);
      setScopeIds([]);
      setCreateOpen(false);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : copy.createFail);
    } finally {
      setBusy(false);
    }
  };

  const revoke = async (id: string) => {
    if (confirmId !== id) {
      setConfirmId(id);
      return;
    }
    setConfirmId(null);
    try {
      await apiFetch(`/api/v1/mcp/tokens/${encodeURIComponent(id)}`, { method: "DELETE" });
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : copy.revokeFail);
    }
  };

  const copyValue = async (value: string, key: string) => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(key);
      window.setTimeout(() => setCopied(null), 1500);
    } catch {
      /* clipboard unavailable: the value is still selectable */
    }
  };

  return (
    <div id="mcp-connections" className="scroll-mt-24 space-y-4">
      {planInactive && (
        <div
          role="status"
          className="rounded-[8px] border border-amber-300 bg-amber-50 px-3.5 py-2.5 text-[12px] leading-relaxed text-amber-900 dark:border-amber-900/50 dark:bg-amber-950/25 dark:text-amber-100"
        >
          <p className="font-semibold">{copy.accessInactiveTitle}</p>
          <p className="mt-0.5">{inactiveMessage}</p>
          <a
            href="/dashboard/plans"
            className="mt-1 inline-block font-semibold underline underline-offset-2"
          >
            {copy.accessInactiveLink}
          </a>
        </div>
      )}

      {/* Connections list */}
      <section className="rounded-[10px] border border-ink/[0.07] bg-white p-4 shadow-[0_16px_40px_-36px_rgba(26,18,48,0.5)] dark:border-fog/[0.07] dark:bg-ink dark:shadow-none sm:p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <h2 className="text-[15px] font-bold text-ink dark:text-fog">{copy.title}</h2>
            <p className="mt-0.5 max-w-3xl text-[12px] leading-relaxed text-ink/65 dark:text-fog/65">
              {copy.sub}
            </p>
          </div>
          <button
            type="button"
            onClick={() => {
              setError(null);
              setCreateOpen(true);
            }}
            disabled={planInactive}
            aria-haspopup="dialog"
            className="inline-flex h-9 shrink-0 items-center rounded-[8px] bg-deep-violet px-4 text-[12px] font-semibold text-white shadow-sm transition hover:bg-deep-violet/90 disabled:opacity-40"
          >
            + {copy.newConnection}
          </button>
        </div>

        {error && !createOpen && (
          <p
            role="alert"
            className="mt-3 rounded-[8px] bg-red-50 px-3 py-2 text-[12px] font-semibold text-red-700 ring-1 ring-red-200"
          >
            {error}
          </p>
        )}

        {created && (
          <div className="mt-4 rounded-[8px] border border-deep-violet/25 bg-deep-violet/[0.05] p-3.5">
            <p className="text-[12px] font-bold text-deep-violet">{copy.tokenOnce}</p>
            <div className="mt-2 flex items-center gap-2">
              <code className="min-w-0 flex-1 truncate rounded-[8px] bg-white px-2.5 py-1.5 font-sans text-[12px] text-ink dark:bg-ink dark:text-fog">
                {created.token}
              </code>
              <button
                type="button"
                onClick={() => void copyValue(created.token, "token")}
                className="shrink-0 rounded-[8px] border border-deep-violet/30 px-3 py-1.5 text-[11.5px] font-semibold text-deep-violet"
              >
                {copied === "token" ? copy.copied : copy.copy}
              </button>
            </div>
            <p className="mt-2 text-[10px] font-bold uppercase tracking-[0.1em] text-[var(--ui-ink-2)]">
              {copy.url}
            </p>
            <div className="mt-1 flex items-center gap-2">
              <code className="min-w-0 flex-1 truncate rounded-[8px] bg-white px-2.5 py-1.5 font-sans text-[11.5px] text-ink dark:bg-ink dark:text-fog">
                {created.mcp_url}
              </code>
              <button
                type="button"
                onClick={() => void copyValue(created.mcp_url, "url")}
                className="shrink-0 rounded-[8px] border border-deep-violet/30 px-3 py-1.5 text-[11.5px] font-semibold text-deep-violet"
              >
                {copied === "url" ? copy.copied : copy.copy}
              </button>
            </div>
            <div className="mt-3 rounded-[8px] border border-ink/[0.08] bg-white px-3 py-2.5 dark:border-fog/[0.1] dark:bg-ink">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="min-w-0 flex-1">
                  <p className="text-[10px] font-bold uppercase tracking-[0.1em] text-[var(--ui-ink-2)]">
                    {copy.museNoteTitle}
                  </p>
                  <p className="mt-0.5 text-[11.5px] leading-relaxed text-ink/65 dark:text-fog/65">
                    {copy.museNote}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() =>
                    void copyValue(musePrompt(created.mcp_url, created.token), "muse")
                  }
                  className="shrink-0 rounded-[8px] bg-deep-violet px-3 py-1.5 text-[11.5px] font-semibold text-white transition hover:bg-deep-violet/90"
                >
                  {copied === "muse" ? copy.copied : copy.copyMusePrompt}
                </button>
              </div>
            </div>
          </div>
        )}

        {rows === null ? (
          <div
            className="mt-4 h-16 animate-pulse rounded-[8px] bg-[var(--ui-sunken)]"
            aria-hidden
          />
        ) : rows.length === 0 ? (
          <p className="mt-4 rounded-[8px] border border-dashed border-ink/[0.12] bg-[var(--ui-sunken)]/40 px-3 py-6 text-center text-[12px] text-ink/65 dark:border-fog/[0.1] dark:bg-fog/[0.04] dark:text-fog/65">
            {copy.empty}
          </p>
        ) : (
          <ul className="mt-4 divide-y divide-ink/[0.06] overflow-hidden rounded-[8px] border border-ink/[0.08] dark:divide-fog/[0.08] dark:border-fog/[0.1]">
            {rows.map((row) => (
              <li
                key={row.id}
                className="flex flex-wrap items-center gap-3 px-3.5 py-3 transition hover:bg-ink/[0.02] dark:hover:bg-fog/[0.03]"
              >
                <span className="min-w-[12rem] flex-1">
                  <span className="block truncate text-[12.5px] font-semibold text-ink dark:text-fog">
                    {row.name}{" "}
                    <span className="font-sans text-[10.5px] font-normal text-ink/65 dark:text-fog/65">
                      {row.prefix}…
                    </span>
                  </span>
                  <span className="mt-0.5 block text-[10.5px] text-ink/65 dark:text-fog/65">
                    {copy.created.replace("{when}", when(row.created_at, copy.never))} ·{" "}
                    {copy.lastUsed.replace("{when}", when(row.last_used_at, copy.never))} ·{" "}
                    {(row.scopes?.length ? row.scopes : ["sayvors:read"])
                      .map((scope) => scopeShortLabel(scope, locale === "ar" ? "ar" : "en"))
                      .join(", ")}
                  </span>
                  <span className="block text-[10.5px] text-ink/65 dark:text-fog/65">
                    {copy.tokenScopeLine.replace("{value}", scopeText(row.channel_scope))}
                  </span>
                </span>
                <span
                  className={`shrink-0 rounded-full px-2 py-0.5 text-[9.5px] font-bold uppercase tracking-wide ${
                    row.revoked_at
                      ? "bg-ink/[0.05] text-ink/65 dark:bg-fog/[0.06] dark:text-fog/65"
                      : "bg-emerald-500/10 text-emerald-600"
                  }`}
                >
                  {row.revoked_at ? copy.revoked : copy.active}
                </span>
                {!row.revoked_at && (
                  <button
                    type="button"
                    onClick={() => void revoke(row.id)}
                    className={`shrink-0 rounded-[8px] px-2.5 py-1 text-[11px] font-semibold transition ${
                      confirmId === row.id
                        ? "bg-red-600 text-white"
                        : "text-red-600 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-500/10"
                    }`}
                  >
                    {confirmId === row.id ? copy.reallyRevoke : copy.revoke}
                  </button>
                )}
                {confirmId === row.id && (
                  <button
                    type="button"
                    onClick={() => setConfirmId(null)}
                    className="text-[11px] font-semibold text-ink/65 underline underline-offset-2 dark:text-fog/65"
                  >
                    {copy.cancel}
                  </button>
                )}
              </li>
            ))}
          </ul>
        )}

        <div className="mt-4 rounded-[8px] bg-[var(--ui-sunken)] px-3.5 py-3 text-[11.5px] leading-relaxed text-ink/65 dark:bg-fog/[0.04] dark:text-fog/65">
          <p className="text-[10px] font-bold uppercase tracking-[0.1em] text-[var(--ui-ink-2)]">
            {copy.howTitle}
          </p>
          <ol className="mt-1.5 list-inside list-decimal space-y-0.5">
            <li>{copy.how1}</li>
            <li>{copy.how2}</li>
            <li>{copy.how3}</li>
          </ol>
        </div>
      </section>

      {/* Workspace MCP Auto Pilot */}
      <section className="rounded-[10px] border border-ink/[0.07] bg-white p-4 shadow-[0_16px_40px_-36px_rgba(26,18,48,0.5)] dark:border-fog/[0.07] dark:bg-ink dark:shadow-none sm:p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <h2 className="flex flex-wrap items-center gap-2 text-[15px] font-bold text-ink dark:text-fog">
              {copy.autoPilotTitle}
              <span
                className={`rounded-full px-2 py-0.5 text-[9.5px] font-bold uppercase tracking-wide ${
                  autoFeatures.length
                    ? "bg-amber-100 text-amber-800 dark:bg-amber-500/15 dark:text-amber-300"
                    : "bg-ink/[0.05] text-ink/65 dark:bg-fog/[0.06] dark:text-fog/65"
                }`}
              >
                {autoApprove
                  ? copy.autoPilotOn
                  : autoPartial
                    ? copy.autoPilotPartial
                        .replace("{n}", String(autoFeatures.length))
                        .replace("{total}", String(ALL_FEATURE_KEYS.length))
                    : copy.autoPilotOff}
              </span>
            </h2>
            <p className="mt-0.5 max-w-3xl text-[11.5px] leading-relaxed text-ink/65 dark:text-fog/65">
              {copy.autoPilotHint}
            </p>
          </div>
          <button
            type="button"
            aria-expanded={autoPilotOpen}
            onClick={() => setAutoPilotOpen((open) => !open)}
            className="h-8 shrink-0 rounded-[8px] border border-ink/[0.1] bg-white px-3 text-[11.5px] font-semibold text-ink/70 transition hover:bg-ink/[0.04] dark:border-fog/[0.12] dark:bg-ink dark:text-fog/70 dark:hover:bg-fog/[0.06]"
          >
            {autoPilotOpen ? copy.hide : copy.configure}
          </button>
        </div>
        {autoPilotOpen && (
          <div className="mt-3">
            <div className="flex flex-wrap items-center justify-end gap-2">
              <div className="flex shrink-0 gap-1.5">
                <button
                  type="button"
                  disabled={settingsLoading || settingsBusy || autoApprove}
                  onClick={() => void saveFeatures([...ALL_FEATURE_KEYS])}
                  className="rounded-[8px] border border-amber-300 bg-white px-2.5 py-1 text-[10.5px] font-semibold text-amber-900 disabled:opacity-40 dark:border-amber-900/50 dark:bg-ink dark:text-amber-200"
                >
                  {copy.autoPilotTurnOnAll}
                </button>
                <button
                  type="button"
                  disabled={settingsLoading || settingsBusy || autoFeatures.length === 0}
                  onClick={() => void saveFeatures([])}
                  className="rounded-[8px] border border-ink/[0.12] bg-white px-2.5 py-1 text-[10.5px] font-semibold text-ink/70 disabled:opacity-40 dark:border-fog/[0.15] dark:bg-ink dark:text-fog/75"
                >
                  {copy.autoPilotTurnOffAll}
                </button>
              </div>
            </div>
            <div className="mt-2.5 grid gap-2 sm:grid-cols-2">
              {AUTOPILOT_FEATURES.map((feature) => (
                <label
                  key={feature.key}
                  className="flex cursor-pointer items-start gap-2 rounded-[8px] border border-ink/[0.08] bg-[var(--ui-sunken)]/50 p-2.5 dark:border-fog/[0.1] dark:bg-fog/[0.04]"
                >
                  <input
                    type="checkbox"
                    checked={autoFeatures.includes(feature.key)}
                    disabled={settingsLoading || settingsBusy}
                    onChange={(event) =>
                      toggleFeature(feature.key, event.target.checked)
                    }
                    className="mt-0.5 h-4 w-4 shrink-0 accent-[#3D1D6E] focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet/40 disabled:opacity-50"
                  />
                  <span className="min-w-0">
                    <span className="block text-[11.5px] font-semibold text-ink dark:text-fog">
                      {copy[feature.labelKey]}
                    </span>
                    <span className="mt-0.5 block text-[10px] leading-relaxed text-ink/65 dark:text-fog/65">
                      {copy[feature.hintKey]}
                    </span>
                  </span>
                </label>
              ))}
            </div>
            {settingsError && (
              <p
                role="alert"
                className="mt-2 rounded-[8px] bg-red-50 px-2.5 py-1.5 text-[11px] font-medium text-red-700 dark:bg-red-950/30 dark:text-red-300"
              >
                {settingsError}
              </p>
            )}
          </div>
        )}
      </section>

      {/* MCP usage */}
      <section className="rounded-[10px] border border-ink/[0.07] bg-white p-4 shadow-[0_16px_40px_-36px_rgba(26,18,48,0.5)] dark:border-fog/[0.07] dark:bg-ink dark:shadow-none sm:p-5">
        <div>
          <h2 className="text-[15px] font-bold text-ink dark:text-fog">{copy.usageTitle}</h2>
          <p className="mt-0.5 text-[11.5px] leading-relaxed text-ink/65 dark:text-fog/65">
            {copy.usageSub}
          </p>
        </div>
        {usageLoading ? (
          <div className="mt-2 h-12 animate-pulse rounded-[8px] bg-[var(--ui-sunken)]" aria-hidden />
        ) : usageError ? (
          <p className="mt-2 rounded-[8px] bg-red-50 px-3 py-2 text-[11.5px] font-medium text-red-700 ring-1 ring-red-200 dark:bg-red-950/30 dark:text-red-300 dark:ring-red-900/50">
            {usageError}
          </p>
        ) : usage ? (
          <div className="mt-2.5 space-y-3">
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
              {[
                { label: copy.usageCalls, value: String(usage.summary.calls) },
                { label: copy.usageErrors, value: String(usage.summary.errors) },
                { label: copy.usageDenied, value: String(usage.summary.denied) },
                {
                  label: copy.usageAvg,
                  value: usage.summary.calls
                    ? `${Math.round(usage.summary.avg_duration_ms)} ms`
                    : "–",
                },
              ].map((item) => (
                <div
                  key={item.label}
                  className="rounded-[8px] border border-ink/[0.08] bg-[var(--ui-sunken)] px-3 py-2 dark:border-fog/[0.1] dark:bg-fog/[0.04]"
                >
                  <p className="text-[9.5px] font-bold uppercase tracking-[0.08em] text-ink/65 dark:text-fog/65">
                    {item.label}
                  </p>
                  <p className="mt-0.5 text-[15px] font-bold text-ink dark:text-fog">
                    {item.value}
                  </p>
                </div>
              ))}
            </div>
            {usage.summary.calls === 0 ? (
              <p className="rounded-[8px] bg-[var(--ui-sunken)] px-3 py-3 text-center text-[11.5px] text-ink/65 dark:bg-fog/[0.04] dark:text-fog/65">
                {copy.usageEmpty}
              </p>
            ) : (
              <div className="grid gap-3 lg:grid-cols-2">
                <div className="overflow-x-auto rounded-[8px] border border-ink/[0.08] dark:border-fog/[0.1]">
                  <table className="w-full min-w-[380px] border-collapse text-start text-[11px]">
                    <thead>
                      <tr className="border-b border-ink/[0.07] text-[9.5px] uppercase tracking-[0.08em] text-ink/65 dark:border-fog/[0.08] dark:text-fog/65">
                        <th className="px-2.5 py-2 text-start">{copy.usageConnection}</th>
                        <th className="px-2 py-2 text-end">{copy.usageCalls}</th>
                        <th className="px-2 py-2 text-end">{copy.usageFailed}</th>
                        <th className="px-2 py-2 text-end">{copy.usageAvg}</th>
                        <th className="px-2.5 py-2 text-end">{copy.usageLastCall}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {usage.credentials
                        .filter((row) => row.calls > 0)
                        .slice(0, 8)
                        .map((row) => (
                          <tr
                            key={`${row.kind}:${row.credential_id ?? row.label}`}
                            className="border-b border-ink/[0.05] last:border-0 dark:border-fog/[0.06]"
                          >
                            <td className="max-w-[160px] truncate px-2.5 py-2 font-semibold text-ink dark:text-fog">
                              {row.label}
                              {row.prefix ? (
                                <span className="ms-1 font-sans text-[9.5px] font-normal text-ink/65 dark:text-fog/65">
                                  {row.prefix}…
                                </span>
                              ) : null}
                            </td>
                            <td className="px-2 py-2 text-end tabular-nums text-ink/70 dark:text-fog/70">
                              {row.calls}
                            </td>
                            <td className="px-2 py-2 text-end tabular-nums text-ink/70 dark:text-fog/70">
                              {row.errors + row.denied}
                            </td>
                            <td className="px-2 py-2 text-end tabular-nums text-ink/70 dark:text-fog/70">
                              {Math.round(row.avg_duration_ms)} ms
                            </td>
                            <td className="whitespace-nowrap px-2.5 py-2 text-end text-ink/65 dark:text-fog/65">
                              {when(row.last_call_at, copy.never)}
                            </td>
                          </tr>
                        ))}
                    </tbody>
                  </table>
                </div>
                <div className="rounded-[8px] border border-ink/[0.08] p-2.5 dark:border-fog/[0.1]">
                  <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-ink/65 dark:text-fog/65">
                    {copy.usageTopTools}
                  </p>
                  <ul className="mt-1.5 space-y-1">
                    {usage.by_tool.slice(0, 6).map((tool) => (
                      <li
                        key={tool.tool_name}
                        className="flex items-center justify-between gap-2 text-[11px]"
                      >
                        <span className="truncate font-sans text-ink/65 dark:text-fog/65">
                          {tool.tool_name}
                        </span>
                        <span className="shrink-0 tabular-nums text-ink/65 dark:text-fog/65">
                          {tool.calls}
                          {tool.failed ? ` · ${tool.failed} failed` : ""}
                        </span>
                      </li>
                    ))}
                  </ul>
                </div>
              </div>
            )}
          </div>
        ) : null}
      </section>

      {/* Connected AI apps (OAuth) */}
      <section className="rounded-[10px] border border-ink/[0.07] bg-white p-4 shadow-[0_16px_40px_-36px_rgba(26,18,48,0.5)] dark:border-fog/[0.07] dark:bg-ink dark:shadow-none sm:p-5">
        <h2 className="text-[15px] font-bold text-ink dark:text-fog">{copy.connectedTitle}</h2>
        <p className="mt-0.5 text-[11.5px] leading-relaxed text-ink/65 dark:text-fog/65">
          {copy.connectedSub}
        </p>
        {connectionsError && (
          <p
            role="alert"
            className="mt-2 rounded-[8px] bg-red-50 px-3 py-2 text-[11.5px] font-medium text-red-700 ring-1 ring-red-200 dark:bg-red-950/30 dark:text-red-300 dark:ring-red-900/50"
          >
            {connectionsError}
          </p>
        )}
        {connections === null ? (
          <div
            aria-hidden
            className="mt-3 h-10 animate-pulse rounded-[8px] bg-[var(--ui-sunken)]"
          />
        ) : connections.length === 0 ? (
          <p className="mt-2 text-[11.5px] text-ink/65 dark:text-fog/65">
            {copy.connectedEmpty}
          </p>
        ) : (
          <ul className="mt-2 divide-y divide-ink/[0.06] overflow-hidden rounded-[8px] border border-ink/[0.08] dark:divide-fog/[0.08] dark:border-fog/[0.1]">
            {connections.map((conn) => (
              <li
                key={conn.id}
                className="flex flex-wrap items-center gap-2 px-3.5 py-3"
              >
                <span className="min-w-[10rem] flex-1">
                  <span className="block truncate text-[12.5px] font-semibold text-ink dark:text-fog">
                    {conn.client_name}
                  </span>
                  <span className="block text-[10.5px] text-ink/65 dark:text-fog/65">
                    {copy.connectedOn.replace(
                      "{when}",
                      when(conn.created_at, copy.never),
                    )}
                    {" · "}
                    {copy.lastUsed.replace(
                      "{when}",
                      when(conn.last_used_at, copy.never),
                    )}
                  </span>
                </span>
                {conn.scopes.map((scope) => (
                  <span
                    key={scope}
                    className="shrink-0 rounded-full bg-emerald-500/10 px-2 py-0.5 text-[9.5px] font-bold uppercase tracking-wide text-emerald-600"
                  >
                    {scopeShortLabel(scope, locale === "ar" ? "ar" : "en")}
                  </span>
                ))}
                <button
                  type="button"
                  onClick={() => void disconnectConnection(conn.id)}
                  className={`shrink-0 rounded-[8px] px-2.5 py-1 text-[11px] font-semibold transition ${
                    confirmConnId === conn.id
                      ? "bg-red-600 text-white"
                      : "text-red-600 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-500/10"
                  }`}
                >
                  {confirmConnId === conn.id
                    ? copy.reallyDisconnect
                    : copy.disconnect}
                </button>
                {confirmConnId === conn.id && (
                  <button
                    type="button"
                    onClick={() => setConfirmConnId(null)}
                    className="text-[11px] font-semibold text-ink/65 underline underline-offset-2 dark:text-fog/65"
                  >
                    {copy.cancel}
                  </button>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>

      {/* Create connection dialog */}
      {createOpen && (
        <div
          className="fixed inset-0 z-[100] flex items-center justify-center bg-ink/50 p-4"
          role="presentation"
          onClick={() => {
            if (!busy) setCreateOpen(false);
          }}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="mcp-create-title"
            onClick={(event) => event.stopPropagation()}
            className="flex max-h-[90vh] w-full max-w-2xl flex-col overflow-hidden rounded-[12px] border border-ink/[0.07] bg-[var(--ui-surface)] shadow-2xl dark:border-fog/[0.07]"
          >
            <div className="flex shrink-0 items-start justify-between gap-3 border-b border-ink/[0.06] px-4 py-3 dark:border-fog/[0.08] sm:px-5">
              <div className="min-w-0">
                <h2 id="mcp-create-title" className="text-[15px] font-bold text-ink dark:text-fog">
                  {copy.create}
                </h2>
                <p className="mt-0.5 text-[11.5px] leading-relaxed text-ink/65 dark:text-fog/65">
                  {copy.sub}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setCreateOpen(false)}
                disabled={busy}
                aria-label={copy.cancel}
                className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-[8px] text-[18px] leading-none text-ink/60 transition hover:bg-ink/[0.05] hover:text-ink disabled:opacity-40 dark:text-fog/60 dark:hover:bg-fog/[0.06] dark:hover:text-fog"
              >
                ×
              </button>
            </div>
            <div className="min-h-0 flex-1 space-y-4 overflow-y-auto overscroll-contain p-4 sm:p-5">
              {error && (
                <p role="alert" className="rounded-[8px] bg-red-50 px-3 py-2 text-[12px] font-semibold text-red-700 ring-1 ring-red-200">
                  {error}
                </p>
              )}
              <label className="block">
                <span className="mb-1 block text-[10px] font-bold uppercase tracking-[0.1em] text-[var(--ui-ink-2)]">
                  {copy.nameLabel}
                </span>
                <input
                  autoFocus
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") void create();
                  }}
                  placeholder={copy.namePh}
                  maxLength={80}
                  disabled={planInactive}
                  className="h-9 w-full rounded-[8px] border border-ink/10 bg-white px-3 text-[12.5px] text-ink outline-none focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-ink/20 disabled:opacity-50 dark:border-fog/10 dark:bg-ink dark:text-fog"
                />
              </label>

              <div>
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="text-[10px] font-bold uppercase tracking-[0.1em] text-[var(--ui-ink-2)]">
                    {copy.scopeLabel}
                  </p>
                  <span className="rounded-full bg-ink/[0.05] px-2 py-0.5 text-[10px] font-semibold text-ink/65 dark:bg-fog/[0.08] dark:text-fog/60">
                    {scopeIds.length === 0
                      ? copy.scopeAll
                      : copy.scopeSelected.replace("{n}", String(scopeIds.length))}
                  </span>
                </div>
                <p className="mt-0.5 text-[10.5px] leading-relaxed text-ink/65 dark:text-fog/65">
                  {copy.scopeHint}
                </p>
                {scopeLoading ? (
                  <div className="mt-2 h-12 animate-pulse rounded-[8px] bg-[var(--ui-sunken)]" aria-hidden />
                ) : scopeError ? (
                  <p className="mt-2 rounded-[8px] bg-red-50 px-3 py-2 text-[11px] font-medium text-red-700 ring-1 ring-red-200 dark:bg-red-950/30 dark:text-red-300 dark:ring-red-900/50">
                    {scopeError}
                  </p>
                ) : scopeOptions.filter((channel) => channel.status === "active").length > 0 ? (
                  <div className="mt-2 grid max-h-52 gap-1.5 overflow-y-auto pe-1 sm:grid-cols-2">
                    {scopeOptions
                      .filter((channel) => channel.status === "active")
                      .map((channel) => (
                      <label
                        key={channel.id}
                        className="flex cursor-pointer items-start gap-2 rounded-[8px] border border-ink/[0.08] bg-[var(--ui-sunken)] p-2 dark:border-fog/[0.1] dark:bg-fog/[0.04]"
                      >
                        <input
                          type="checkbox"
                          checked={scopeIds.includes(channel.id)}
                          onChange={(event) =>
                            setScopeIds((prev) =>
                              event.target.checked
                                ? [...new Set([...prev, channel.id])]
                                : prev.filter((id) => id !== channel.id),
                            )
                          }
                          className="mt-0.5 h-4 w-4 shrink-0 accent-[#3D1D6E] focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet/40"
                        />
                        <span className="min-w-0">
                          <span className="block truncate text-[11.5px] font-semibold text-ink dark:text-fog">
                            {channel.name}
                          </span>
                          <span className="block text-[9.5px] uppercase tracking-wide text-ink/65 dark:text-fog/65">
                            {channel.platform.replace("_", " ")} · {channel.status}
                          </span>
                        </span>
                      </label>
                    ))}
                  </div>
                ) : null}
              </div>

              <div>
                <p className="mb-1.5 text-[10px] font-bold uppercase tracking-[0.1em] text-[var(--ui-ink-2)]">
                  {copy.scopesLabel}
                </p>
                <div className="space-y-1.5">
                  <label
                    className={`flex cursor-pointer items-start gap-2 rounded-[8px] border p-2.5 ${
                      createAutoPilot
                        ? "border-amber-300 bg-amber-50 dark:border-amber-900/50 dark:bg-amber-950/25"
                        : "border-ink/[0.08] bg-[var(--ui-sunken)] dark:border-fog/[0.1] dark:bg-fog/[0.04]"
                    }`}
                  >
                    <input
                      type="checkbox"
                      checked={createAutoPilot}
                      onChange={(event) => setCreateAutoPilot(event.target.checked)}
                      className="mt-0.5 h-4 w-4 shrink-0 accent-[#3D1D6E] focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet/40"
                    />
                    <span className="min-w-0">
                      <span className="block text-[12px] font-semibold text-ink dark:text-fog">
                        {copy.createAutoPilot}
                      </span>
                      <span className="mt-0.5 block text-[10.5px] leading-relaxed text-ink/65 dark:text-fog/65">
                        {copy.createAutoPilotHint}
                      </span>
                    </span>
                  </label>
                  {[
                    {
                      checked: allowDrafts,
                      set: setAllowDrafts,
                      label: copy.allowDrafts,
                      hint: copy.allowDraftsHint,
                    },
                    {
                      checked: allowWrite,
                      set: setAllowWrite,
                      label: copy.allowWrite,
                      hint: copy.allowWriteHint,
                    },
                    {
                      checked: allowPublish,
                      set: setAllowPublish,
                      label: copy.allowPublish,
                      hint: copy.allowPublishHint,
                    },
                  ].map((item) => (
                    <label
                      key={item.label}
                      className="flex cursor-pointer items-start gap-2 rounded-[8px] border border-ink/[0.08] bg-[var(--ui-sunken)] p-2.5 dark:border-fog/[0.1] dark:bg-fog/[0.04]"
                    >
                      <input
                        type="checkbox"
                        checked={createAutoPilot || item.checked}
                        disabled={createAutoPilot}
                        onChange={(event) => item.set(event.target.checked)}
                        className="mt-0.5 h-4 w-4 shrink-0 accent-[#3D1D6E] focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet/40 disabled:opacity-50"
                      />
                      <span className="min-w-0">
                        <span className="block text-[12px] font-semibold text-ink dark:text-fog">
                          {item.label}
                        </span>
                        <span className="mt-0.5 block text-[10.5px] leading-relaxed text-ink/65 dark:text-fog/65">
                          {item.hint}
                        </span>
                      </span>
                    </label>
                  ))}
                </div>
              </div>
            </div>
            <div className="flex shrink-0 items-center justify-end gap-2 border-t border-ink/[0.06] bg-[var(--ui-surface)] px-4 py-3 dark:border-fog/[0.08] sm:px-5">
              <button
                type="button"
                onClick={() => setCreateOpen(false)}
                disabled={busy}
                className="rounded-[8px] border border-ink/[0.1] px-3.5 py-2 text-[12px] font-semibold text-ink/70 disabled:opacity-40 dark:border-fog/[0.12] dark:text-fog/70"
              >
                {copy.cancel}
              </button>
              <button
                type="button"
                onClick={() => void create()}
                disabled={busy || !name.trim() || planInactive}
                className="rounded-[8px] bg-deep-violet px-4 py-2 text-[12px] font-semibold text-white transition hover:bg-deep-violet/90 disabled:opacity-40"
              >
                {busy ? copy.creating : copy.create}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
