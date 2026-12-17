/**
 * Human copy for MCP OAuth scopes shown on the consent page and in
 * Settings -> Connections. The backend sends the requested scope ids; the UI
 * decides how to describe them so EN/AR copy stays localised.
 */

export type McpScopeLocale = "en" | "ar";

export interface McpScopeCopy {
  badge: string;
  allow: string;
  note: string;
  lines: string[];
}

export const KNOWN_MCP_SCOPES = [
  "sayvors:read",
  "sayvors:draft",
  "sayvors:write",
  "sayvors:publish",
] as const;

export type KnownMcpScope = (typeof KNOWN_MCP_SCOPES)[number];

const READ_ONLY: Record<McpScopeLocale, McpScopeCopy> = {
  en: {
    badge: "Read-only access",
    allow: "Allow read-only access",
    note: "It cannot change anything, send messages, publish replies or delete data.",
    lines: [
      "Read your business profile, hours and connected locations",
      "Read Google reviews and review summaries",
      "Read support tickets and monthly reports",
    ],
  },
  ar: {
    badge: "وصول للقراءة فقط",
    allow: "السماح بالوصول للقراءة فقط",
    note: "لا يمكنه تغيير أي بيانات أو إرسال رسائل أو نشر ردود أو حذف أي شيء.",
    lines: [
      "قراءة ملف نشاطك وساعات العمل والمواقع المرتبطة",
      "قراءة مراجعات Google وملخصات المراجعات",
      "قراءة تذاكر الدعم والتقارير الشهرية",
    ],
  },
};

const BROADER: Record<McpScopeLocale, McpScopeCopy> = {
  en: {
    badge: "Access requested",
    allow: "Allow requested access",
    note: "Drafts and requests never bypass your approval in Sayvors: anything sent or published still needs a human decision.",
    lines: [],
  },
  ar: {
    badge: "صلاحيات مطلوبة",
    allow: "السماح بالصلاحيات المطلوبة",
    note: "المسودات والطلبات لا تتجاوز موافقتك في Sayvors: أي إرسال أو نشر يحتاج قراراً بشرياً.",
    lines: [],
  },
};

const SCOPE_LINES: Record<
  Exclude<KnownMcpScope, "sayvors:read">,
  Record<McpScopeLocale, string>
> = {
  "sayvors:draft": {
    en: "Prepare drafts and approval requests inside Sayvors (nothing is sent or published)",
    ar: "إعداد مسودات وطلبات موافقة داخل Sayvors (لا يُرسل أو يُنشر شيء)",
  },
  "sayvors:write": {
    en: "Update routine support tickets inside Sayvors",
    ar: "تحديث تذاكر الدعم الروتينية داخل Sayvors",
  },
  "sayvors:publish": {
    en: "Request publish or send actions (each one waits for your approval in Sayvors)",
    ar: "طلب إجراءات النشر أو الإرسال (كل إجراء ينتظر موافقتك في Sayvors)",
  },
};

export function requestedScopes(scopes: string[] | null | undefined): string[] {
  if (!scopes || scopes.length === 0) return ["sayvors:read"];
  return scopes;
}

export function isReadOnlyRequest(scopes: string[] | null | undefined): boolean {
  return requestedScopes(scopes).every((scope) => scope === "sayvors:read");
}

export function describeMcpScopes(
  scopes: string[] | null | undefined,
  locale: McpScopeLocale,
): McpScopeCopy {
  const list = requestedScopes(scopes);
  if (isReadOnlyRequest(list)) return READ_ONLY[locale];

  const base = BROADER[locale];
  const lines = list.map((scope) => {
    if (scope === "sayvors:read") return READ_ONLY[locale].lines[0];
    if (scope in SCOPE_LINES) {
      return SCOPE_LINES[scope as Exclude<KnownMcpScope, "sayvors:read">][locale];
    }
    return scope;
  });
  return { ...base, lines };
}

export function scopeShortLabel(scope: string, locale: McpScopeLocale): string {
  const labels: Record<string, Record<McpScopeLocale, string>> = {
    "sayvors:read": { en: "Read-only", ar: "قراءة فقط" },
    "sayvors:draft": { en: "Drafts", ar: "مسودات" },
    "sayvors:write": { en: "Ticket writes", ar: "تحديث التذاكر" },
    "sayvors:publish": { en: "Publish requests", ar: "طلبات النشر" },
  };
  return labels[scope]?.[locale] ?? scope;
}
