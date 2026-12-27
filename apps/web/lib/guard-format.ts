/**
 * Readable formatting for Guard values shown in Brand Protection diffs,
 * location pages and scan errors. Keeps raw JSON/objects out of the UI while
 * preserving the exact stored values used for comparisons.
 */

export interface GuardValueLabels {
  allDay: string;
  closed: string;
}

const DEFAULT_LABELS: GuardValueLabels = {
  allDay: "Open 24 hours",
  closed: "Closed",
};

const HOUR_DAYS = [
  "Monday",
  "Tuesday",
  "Wednesday",
  "Thursday",
  "Friday",
  "Saturday",
  "Sunday",
];

const ATTRIBUTE_LABELS: Record<string, string> = {
  url_facebook: "Facebook",
  url_instagram: "Instagram",
  url_linkedin: "LinkedIn",
  url_twitter: "X / Twitter",
  url_youtube: "YouTube",
  url_tiktok: "TikTok",
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function humanizeKey(key: string): string {
  const cleaned = key.replace(/^url_/, "").replace(/_/g, " ");
  return cleaned.charAt(0).toUpperCase() + cleaned.slice(1);
}

export function parseGuardStructured(value: unknown): unknown {
  if (typeof value !== "string") return value;
  const trimmed = value.trim();
  if (
    (trimmed.startsWith("{") && trimmed.endsWith("}")) ||
    (trimmed.startsWith("[") && trimmed.endsWith("]"))
  ) {
    try {
      return JSON.parse(trimmed);
    } catch {
      return value;
    }
  }
  return value;
}

export function isEmptyGuardValue(value: unknown): boolean {
  if (value === null || value === undefined) return true;
  if (typeof value === "string") {
    const trimmed = value.trim();
    return !trimmed || trimmed === "[]" || trimmed === "{}";
  }
  if (Array.isArray(value)) return value.length === 0;
  if (isRecord(value)) return Object.keys(value).length === 0;
  return false;
}

function canonicalize(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(canonicalize);
  if (isRecord(value)) {
    const out: Record<string, unknown> = {};
    for (const key of Object.keys(value).sort()) {
      out[key] = canonicalize(value[key]);
    }
    return out;
  }
  return value;
}

/** Stable comparison key so whitespace/object-key order does not fake a diff. */
export function guardValueCanonical(value: unknown): string {
  try {
    return JSON.stringify(canonicalize(value)) ?? "undefined";
  } catch {
    return String(value);
  }
}

function dayLabel(index: number, locale: string): string {
  const date = new Date(Date.UTC(2024, 0, 1 + index, 12));
  return new Intl.DateTimeFormat(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US", {
    weekday: "short",
    timeZone: "UTC",
  }).format(date);
}

function formatDateValue(value: unknown, locale: string): string {
  const raw = String(value ?? "").slice(0, 10);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(raw)) return String(value ?? "");
  const date = new Date(`${raw}T12:00:00Z`);
  if (Number.isNaN(date.getTime())) return raw;
  return new Intl.DateTimeFormat(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US", {
    year: "numeric",
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  }).format(date);
}

function hourState(item: Record<string, unknown>, labels: GuardValueLabels): string {
  const open = String(item.open ?? "").trim();
  const close = String(item.close ?? "").trim();
  const closed =
    Boolean(item.closed) || (!open && !close && !Boolean(item.all_day));
  if (closed) return labels.closed;
  if (
    Boolean(item.all_day) ||
    (open === "00:00" && (close === "24:00" || close === "00:00" || !close))
  ) {
    return labels.allDay;
  }
  if (open && close) return `${open}–${close}`;
  return open || close || labels.closed;
}

function formatRegularHours(
  value: unknown,
  locale: string,
  labels: GuardValueLabels,
): string {
  const parsed = parseGuardStructured(value);
  if (!isRecord(parsed)) return formatPrimitive(parsed);
  const groups: Array<{ start: number; end: number; text: string }> = [];
  HOUR_DAYS.forEach((day, index) => {
    const item = parsed[day];
    if (!isRecord(item)) return;
    const text = hourState(item, labels);
    const last = groups[groups.length - 1];
    if (last && last.end === index - 1 && last.text === text) {
      last.end = index;
      return;
    }
    groups.push({ start: index, end: index, text });
  });
  if (!groups.length) return formatRecord(parsed);
  return groups
    .map((group) => {
      const startLabel = dayLabel(group.start, locale);
      const endLabel = dayLabel(group.end, locale);
      const range =
        group.start === group.end
          ? startLabel
          : `${startLabel}–${endLabel}`;
      return `${range}: ${group.text}`;
    })
    .join(" · ");
}

function formatSpecialHours(value: unknown, locale: string): string {
  const parsed = parseGuardStructured(value);
  if (!Array.isArray(parsed)) return formatPrimitive(parsed);
  return parsed
    .map((item) => {
      if (!isRecord(item)) return formatPrimitive(item);
      const date = formatDateValue(item.date, locale);
      const hours = String(item.hours ?? item.open ?? "").trim();
      const reason = String(item.reason ?? "").trim();
      const bits = [date, hours].filter(Boolean).join(": ");
      return reason ? `${bits} (${reason})` : bits || formatRecord(item);
    })
    .filter(Boolean)
    .join(" · ");
}

function formatMoreHours(value: unknown): string {
  const parsed = parseGuardStructured(value);
  if (!Array.isArray(parsed)) return formatPrimitive(parsed);
  return parsed
    .map((item) => {
      if (!isRecord(item)) return formatPrimitive(item);
      const name = String(item.type ?? item.name ?? "Hours");
      const open = String(item.open ?? "").trim();
      const close = String(item.close ?? "").trim();
      if (!open && !close) return name;
      return `${name}: ${open}–${close}`;
    })
    .filter(Boolean)
    .join(" · ");
}

function formatAttributes(value: unknown): string {
  const parsed = parseGuardStructured(value);
  if (!isRecord(parsed)) return formatPrimitive(parsed);
  const entries = Object.entries(parsed).filter(
    ([, item]) => !isEmptyGuardValue(item),
  );
  if (!entries.length) return "";
  return entries
    .map(([key, item]) => {
      const label = ATTRIBUTE_LABELS[key] || humanizeKey(key);
      return `${label}: ${formatPrimitive(item)}`;
    })
    .join(" · ");
}

function formatRecord(value: Record<string, unknown>): string {
  const entries = Object.entries(value).filter(
    ([, item]) => !isEmptyGuardValue(item),
  );
  if (!entries.length) return "";
  return entries
    .map(([key, item]) => `${humanizeKey(key)}: ${formatPrimitive(item)}`)
    .join(" · ");
}

function formatPrimitive(value: unknown): string {
  if (isEmptyGuardValue(value)) return "";
  if (Array.isArray(value)) {
    return value
      .map((item) => formatPrimitive(item))
      .filter(Boolean)
      .join(", ");
  }
  if (isRecord(value)) return formatRecord(value);
  if (typeof value === "boolean") return value ? "true" : "false";
  return String(value);
}

export function formatGuardValue(
  field: string | undefined,
  value: unknown,
  locale: string,
  labels: GuardValueLabels = DEFAULT_LABELS,
): string {
  if (isEmptyGuardValue(value)) return "";
  if (field === "regular_hours") {
    const parsed = parseGuardStructured(value);
    if (isRecord(parsed)) return formatRegularHours(parsed, locale, labels);
  }
  if (field === "special_hours") return formatSpecialHours(value, locale);
  if (field === "more_hours") return formatMoreHours(value);
  if (field === "attributes") return formatAttributes(value);
  if (field === "address_lines" || field === "services" || field === "labels") {
    const parsed = parseGuardStructured(value);
    if (Array.isArray(parsed)) return formatPrimitive(parsed);
  }
  return formatPrimitive(parseGuardStructured(value));
}

export type ScanErrorKind = "db_closed" | "timeout" | "other";

export function classifyScanError(raw: string | null | undefined): ScanErrorKind {
  const text = String(raw || "").toLowerCase();
  if (
    text.includes("connection is closed") ||
    text.includes("connection was closed") ||
    text.includes("connection already closed")
  ) {
    return "db_closed";
  }
  if (text.includes("timed out") || text.includes("timeout")) return "timeout";
  return "other";
}

/** Keep one concise diagnostic line and drop SQL parameters/statements. */
export function summarizeScanError(raw: string | null | undefined): string {
  if (!raw) return "";
  let text = String(raw).replace(/\s+/g, " ").trim();
  const sqlIndex = text.indexOf(" [SQL:");
  if (sqlIndex > 0) text = text.slice(0, sqlIndex).trim();
  text = text.replace(/^\((?:sqlalchemy|psycopg|asyncpg)[^)]*\)\s*/i, "");
  text = text.replace(/^<class '[^']+'>:\s*/i, "");
  if (text.length > 180) {
    text = `${text.slice(0, 177).trimEnd()}…`;
  }
  return text;
}
