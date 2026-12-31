"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { apiFetch } from "@/lib/api-rag";
import { copyToClipboard } from "@/lib/clipboard";
import { useI18n } from "@/lib/i18n/I18nProvider";

interface GuideField {
  key: string;
  label: string;
  value: string;
  hint: string | null;
  multiline: boolean;
  copyable: boolean;
}

interface EvidencePacketManifest {
  domain?: { domain?: string | null };
  rdap?: {
    registrar?: string | null;
    abuse_email?: string | null;
    created_at?: string | null;
    raw_sha256?: string | null;
  };
  tls?: { sha256?: string | null };
  http?: { status?: number | null; content_sha256?: string | null };
  fingerprints?: { detected_value_sha256?: string | null };
}

interface EvidencePacket {
  alert_id: string;
  alert_type: string;
  brand_name: string;
  generated_at: string;
  complaint_text: string;
  form_url: string;
  maps_urls: Array<{
    role: string;
    place_id: string;
    name: string;
    url: string;
  }>;
  maps_urls_csv: string;
  manifest: EvidencePacketManifest;
  submission_log: Record<string, unknown>;
  recheck_reminders: Array<{ weeks: number; due_at: string; label: string }>;
}

interface ReportGuide {
  alert_id: string;
  alert_type: string;
  brand_name: string;
  listing_name: string | null;
  category: string;
  category_reason: string;
  form_url: string;
  maps_url: string | null;
  fields: GuideField[];
  explanation: string;
  checklist: string[];
  notes: string[];
}

const WEBSITE_ALERT_TYPES = [
  "LOOKALIKE_DOMAIN",
  "WEBSITE_IMPERSONATION",
  "UNAUTHORIZED_AGENT_SITE",
  "UNEXPECTED_SUBDOMAIN",
];

function isWebsiteAlert(alertType: string | undefined): boolean {
  return Boolean(alertType && WEBSITE_ALERT_TYPES.includes(alertType));
}

const COPY = {
  en: {
    eyebrow: "BRAND PROTECTION · REPORT GUIDE",
    title: "Google report guide",
    subtitle:
      "Use these exact details in the Google Business Redressal Complaint Form. Specific facts and quoted listing content help reviewers act faster.",
    websiteSubtitle:
      "Use these exact details to report this website to Google Safe Browsing and to the domain registrar/host. Specific facts help reviewers act faster.",
    back: "Back to Brand protection",
    loading: "Loading report guide…",
    loadFailed: "Could not load this report guide.",
    retry: "Retry",
    brand: "Brand",
    categoryTitle: "Select this in Google's form",
    categoryHint:
      "Under “Identify the content that might lead to fraudulent activity”, choose:",
    websiteCategoryTitle: "How to report this website",
    websiteCategoryHint:
      "This is a website impersonation alert. Report it to Google Safe Browsing and to the registrar/host abuse contact below.",
    websiteCategoryChip: "Safe Browsing + Registrar abuse",
    formCta: "Open Google Business Redressal Complaint Form",
    safeBrowsingCta: "Open Google Safe Browsing report",
    mapsCta: "Open the Google Maps listing",
    fieldsTitle: "What to put in each field",
    fieldsHint: "Copy each value into the matching field on Google's form.",
    copy: "Copy",
    copied: "Copied",
    copyFailed: "Could not copy. Select the text and copy it manually.",
    emptyValue: "Enter this yourself in the form",
    checklistTitle: "Before you submit",
    notesTitle: "Good to know",
    bottomCta: "Open Google form",
    backToGuard: "Back to Brand protection",
    explanationLabel: "Why you believe the content is malicious",
    packetTitle: "Evidence packet",
    packetHint:
      "Complaint text, Google Maps URL CSV, technical manifest, submission log and re-check reminders.",
    packetBuild: "Build evidence packet",
    packetBuilding: "Building…",
    packetFailed: "Could not build the evidence packet.",
    packetComplaint: "Complaint text",
    packetCsv: "Google Maps URLs CSV",
    packetDownloadCsv: "Download CSV",
    packetManifest: "Evidence manifest",
    packetSubmission: "Submission log",
    packetReminders: "Re-check reminders",
    packetEmptyLog: "Nothing submitted yet.",
  },
  ar: {
    eyebrow: "حماية النشاط · دليل الإبلاغ",
    title: "دليل الإبلاغ إلى Google",
    subtitle:
      "استخدم هذه التفاصيل نفسها في نموذج شكوى Google Business Redressal. الحقائق المحددة ونصوص القائمة المقتبسة تساعد المقيّمين على التصرف بسرعة.",
    websiteSubtitle:
      "استخدم هذه التفاصيل للإبلاغ عن هذا الموقع إلى Google Safe Browsing وإلى الشركة المسجّلة/المستضيف. الحقائق المحددة تساعد المقيّمين على التصرف بسرعة.",
    back: "العودة إلى حماية النشاط",
    loading: "جارٍ تحميل دليل الإبلاغ…",
    loadFailed: "تعذّر تحميل دليل الإبلاغ.",
    retry: "إعادة المحاولة",
    brand: "النشاط",
    categoryTitle: "اختر هذا في نموذج Google",
    categoryHint:
      "ضمن «حدد المحتوى الذي قد يؤدي إلى نشاط احتيالي»، اختر:",
    websiteCategoryTitle: "كيفية الإبلاغ عن هذا الموقع",
    websiteCategoryHint:
      "هذا تنبيه انتحال موقع. أبلغ عنه إلى Google Safe Browsing وإلى جهة اتصال الإساءة لدى المسجّل/المستضيف بالأسفل.",
    websiteCategoryChip: "Safe Browsing + إساءة المسجّل",
    formCta: "فتح نموذج شكوى Google Business Redressal",
    safeBrowsingCta: "فتح نموذج الإبلاغ في Google Safe Browsing",
    mapsCta: "فتح القائمة في Google Maps",
    fieldsTitle: "ما تكتبه في كل حقل",
    fieldsHint: "انسخ كل قيمة إلى الحقل المطابق في نموذج Google.",
    copy: "نسخ",
    copied: "تم النسخ",
    copyFailed: "تعذّر النسخ. حدّد النص وانسخه يدوياً.",
    emptyValue: "اكتب هذا بنفسك في النموذج",
    checklistTitle: "قبل الإرسال",
    notesTitle: "معلومات مهمة",
    bottomCta: "فتح نموذج Google",
    backToGuard: "العودة إلى حماية النشاط",
    explanationLabel: "لماذا تعتقد أن المحتوى ضار",
    packetTitle: "حزمة الأدلة",
    packetHint:
      "نص الشكوى، ملف CSV لروابط Google Maps، البيان التقني، سجل الإرسال وتذكيرات إعادة الفحص.",
    packetBuild: "إنشاء حزمة الأدلة",
    packetBuilding: "جارٍ الإنشاء…",
    packetFailed: "تعذّر إنشاء حزمة الأدلة.",
    packetComplaint: "نص الشكوى",
    packetCsv: "CSV روابط Google Maps",
    packetDownloadCsv: "تنزيل CSV",
    packetManifest: "بيان الأدلة",
    packetSubmission: "سجل الإرسال",
    packetReminders: "تذكيرات إعادة الفحص",
    packetEmptyLog: "لم يتم إرسال شيء بعد.",
  },
} as const;

type Copy = (typeof COPY)["en"] | (typeof COPY)["ar"];

export default function GuardReportGuidePage({
  alertId: alertIdProp,
  backHref,
}: {
  /** Set when rendered inside Protection → Alerts & cases. */
  alertId?: string;
  backHref?: string;
} = {}) {
  const params = useParams<{ alertId?: string }>();
  const alertId =
    alertIdProp ||
    (typeof params?.alertId === "string" ? params.alertId : "");
  const { locale } = useI18n();
  const copy = (locale === "ar" ? COPY.ar : COPY.en) as Copy;
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [packet, setPacket] = useState<EvidencePacket | null>(null);
  const [packetBusy, setPacketBusy] = useState(false);
  const [packetError, setPacketError] = useState<string | null>(null);

  const guideQuery = useQuery({
    queryKey: ["guard", "report-guide", alertId],
    enabled: Boolean(alertId),
    queryFn: () =>
      apiFetch(
        `/api/v1/guard/alerts/${encodeURIComponent(alertId)}/report-guide`,
      ) as Promise<ReportGuide>,
  });
  const guide = guideQuery.data;
  const websiteGuide = isWebsiteAlert(guide?.alert_type);

  const handleCopy = async (key: string, value: string) => {
    setError(null);
    const ok = await copyToClipboard(value);
    if (!ok) {
      setError(copy.copyFailed);
      return;
    }
    setCopiedKey(key);
    setNotice(copy.copied);
    window.setTimeout(() => {
      setCopiedKey((current) => (current === key ? null : current));
    }, 2000);
  };

  const loadPacket = async () => {
    setPacketBusy(true);
    setPacketError(null);
    try {
      const out = (await apiFetch(
        `/api/v1/guard/alerts/${encodeURIComponent(alertId)}/evidence-packet`,
      )) as EvidencePacket;
      setPacket(out);
    } catch {
      setPacketError(copy.packetFailed);
    } finally {
      setPacketBusy(false);
    }
  };

  const downloadCsv = () => {
    if (!packet?.maps_urls_csv) return;
    const blob = new Blob([packet.maps_urls_csv], {
      type: "text/csv;charset=utf-8",
    });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `guard-evidence-${alertId}.csv`;
    link.click();
    URL.revokeObjectURL(url);
  };

  const manifestEntries: Array<[string, string | number | null | undefined]> =
    packet
      ? [
          ["domain", packet.manifest.domain?.domain],
          ["registrar", packet.manifest.rdap?.registrar],
          ["abuse_email", packet.manifest.rdap?.abuse_email],
          ["domain_created_at", packet.manifest.rdap?.created_at],
          ["rdap_sha256", packet.manifest.rdap?.raw_sha256],
          ["tls_sha256", packet.manifest.tls?.sha256],
          ["http_status", packet.manifest.http?.status],
          ["content_sha256", packet.manifest.http?.content_sha256],
          [
            "detected_value_sha256",
            packet.manifest.fingerprints?.detected_value_sha256,
          ],
        ]
      : [];
  const manifestRows = manifestEntries.filter(
    ([, value]) => value !== null && value !== undefined && value !== "",
  );

  return (
    <div className="team-ui h-full overflow-y-auto">
      <div className="w-full space-y-4 px-4 py-4 sm:px-6 sm:py-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <p className="text-[10px] font-bold uppercase tracking-[0.16em] text-[var(--ui-ink-2)]">
              {copy.eyebrow}
            </p>
            <h1 className="mt-1 text-[20px] font-bold tracking-tight text-[var(--ui-text)] sm:text-[24px]">
              {copy.title}
            </h1>
            <p className="mt-1 max-w-2xl text-[12px] leading-relaxed text-[var(--ui-ink-2)]">
              {websiteGuide ? copy.websiteSubtitle : copy.subtitle}
            </p>
            {guide && (
              <p className="mt-2 text-[12px] font-semibold text-[var(--ui-ink-2)]">
                {guide.brand_name}
                {guide.listing_name ? ` · ${guide.listing_name}` : ""}
              </p>
            )}
          </div>
          <Link
            href={backHref ?? "/dashboard/guard#brand-protection"}
            className="inline-flex h-8 items-center rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 text-[11.5px] font-bold text-deep-violet hover:bg-[var(--ui-sunken)]"
          >
            ← {backHref ? (locale === "ar" ? "رجوع إلى التنبيهات والحالات" : "Back to Alerts & cases") : copy.back}
          </Link>
        </div>

        {notice && (
          <p
            role="status"
            className="rounded-[8px] border border-emerald-200 bg-emerald-50 px-3 py-2 text-[11.5px] font-semibold text-emerald-700"
          >
            {notice}
          </p>
        )}
        {error && (
          <p
            role="alert"
            className="rounded-[8px] border border-red-200 bg-red-50 px-3 py-2 text-[11.5px] font-semibold text-red-700"
          >
            {error}
          </p>
        )}

        {guideQuery.isPending ? (
          <div
            className="h-40 animate-pulse rounded-[8px] bg-[var(--ui-sunken)]"
            aria-label={copy.loading}
          />
        ) : guideQuery.isError ? (
          <div className="rounded-[8px] border border-red-200 bg-red-50 px-3 py-2.5 text-[12px] text-red-700">
            {copy.loadFailed}{" "}
            <button
              type="button"
              onClick={() => void guideQuery.refetch()}
              className="font-bold underline"
            >
              {copy.retry}
            </button>
          </div>
        ) : !guide ? null : (
          <>
            <section className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-4 shadow-[0_16px_40px_-36px_rgba(26,18,48,0.5)] sm:p-5 dark:shadow-none">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="text-[11px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                    {websiteGuide ? copy.websiteCategoryTitle : copy.categoryTitle}
                  </p>
                  <p className="mt-1 text-[11.5px] text-[var(--ui-ink-2)]">
                    {websiteGuide ? copy.websiteCategoryHint : copy.categoryHint}
                  </p>
                  <span className="mt-2 inline-flex rounded-full bg-deep-violet px-3 py-1 text-[12px] font-bold text-white">
                    {websiteGuide ? copy.websiteCategoryChip : guide.category}
                  </span>
                  <p className="mt-2 max-w-2xl text-[11.5px] leading-relaxed text-[var(--ui-ink-2)]">
                    {guide.category_reason}
                  </p>
                </div>
                <div className="flex flex-col gap-2 sm:items-end">
                  <a
                    href={guide.form_url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex h-8 items-center justify-center rounded-[8px] bg-deep-violet px-3 text-[11.5px] font-bold text-white transition hover:bg-deep-violet/90 active:translate-y-px"
                  >
                    {websiteGuide ? copy.safeBrowsingCta : copy.formCta} ↗
                  </a>
                  {guide.maps_url && (
                    <a
                      href={guide.maps_url}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex h-8 items-center justify-center rounded-[8px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-3 text-[11.5px] font-bold text-[var(--ui-text)] transition hover:bg-[var(--ui-sunken)] active:translate-y-px"
                    >
                      {copy.mapsCta} ↗
                    </a>
                  )}
                </div>
              </div>
            </section>

            <section className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-4 shadow-[0_16px_40px_-36px_rgba(26,18,48,0.5)] sm:p-5 dark:shadow-none">
              <h2 className="text-[14.5px] font-bold tracking-tight text-[var(--ui-text)]">
                {copy.fieldsTitle}
              </h2>
              <p className="mt-1 text-[11.5px] text-[var(--ui-ink-2)]">
                {copy.fieldsHint}
              </p>
              <ul className="mt-4 space-y-3">
                {guide.fields.map((field) => (
                  <li
                    key={field.key}
                    className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-3.5"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="min-w-0">
                        <h3 className="text-[12px] font-bold text-[var(--ui-text)]">
                          {field.label}
                        </h3>
                        {field.hint && (
                          <p className="mt-1 text-[11px] leading-relaxed text-[var(--ui-ink-2)]">
                            {field.hint}
                          </p>
                        )}
                      </div>
                      {field.copyable && field.value && (
                        <button
                          type="button"
                          onClick={() => void handleCopy(field.key, field.value)}
                          className="inline-flex h-7 shrink-0 items-center rounded-[8px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-2.5 text-[10.5px] font-bold text-deep-violet transition hover:bg-deep-violet/5 active:translate-y-px"
                        >
                          {copiedKey === field.key ? copy.copied : copy.copy}
                        </button>
                      )}
                    </div>
                    {field.value ? (
                      <div
                        className={`mt-2.5 whitespace-pre-wrap break-words rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3 text-[12px] leading-relaxed text-[var(--ui-text)] ${
                          field.multiline ? "" : "font-sans text-[11.5px]"
                        }`}
                      >
                        {field.value}
                      </div>
                    ) : (
                      <p className="mt-2.5 rounded-[8px] border border-dashed border-[var(--ui-line-strong)] bg-[var(--ui-surface)] p-3 text-[11.5px] text-[var(--ui-ink-2)]">
                        {copy.emptyValue}
                      </p>
                    )}
                  </li>
                ))}
              </ul>
            </section>

            <section className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-4 shadow-[0_16px_40px_-36px_rgba(26,18,48,0.5)] sm:p-5 dark:shadow-none">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="min-w-0">
                  <h2 className="text-[14.5px] font-bold tracking-tight text-[var(--ui-text)]">
                    {copy.packetTitle}
                  </h2>
                  <p className="mt-1 text-[11.5px] text-[var(--ui-ink-2)]">
                    {copy.packetHint}
                  </p>
                </div>
                {!packet && (
                  <button
                    type="button"
                    onClick={() => void loadPacket()}
                    disabled={packetBusy}
                    className="inline-flex h-8 shrink-0 items-center justify-center rounded-[8px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-3 text-[11.5px] font-bold text-[var(--ui-text)] transition hover:bg-[var(--ui-sunken)] active:translate-y-px disabled:opacity-50"
                  >
                    {packetBusy ? copy.packetBuilding : copy.packetBuild}
                  </button>
                )}
              </div>
              {packetError && (
                <p className="mt-3 rounded-[8px] border border-red-200 bg-red-50 px-3 py-2 text-[11.5px] font-semibold text-red-700">
                  {packetError}
                </p>
              )}
              {packet && (
                <div className="mt-4 space-y-3">
                  <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-3.5">
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <h3 className="text-[12px] font-bold text-[var(--ui-text)]">
                        {copy.packetComplaint}
                      </h3>
                      <button
                        type="button"
                        onClick={() =>
                          void handleCopy("packet-complaint", packet.complaint_text)
                        }
                        className="inline-flex h-7 items-center rounded-[8px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-2.5 text-[10.5px] font-bold text-deep-violet transition hover:bg-deep-violet/5 active:translate-y-px"
                      >
                        {copiedKey === "packet-complaint" ? copy.copied : copy.copy}
                      </button>
                    </div>
                    <p className="mt-2 whitespace-pre-wrap break-words text-[12px] leading-relaxed text-[var(--ui-text)]">
                      {packet.complaint_text}
                    </p>
                  </div>

                  <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-3.5">
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <h3 className="text-[12px] font-bold text-[var(--ui-text)]">
                        {copy.packetCsv}
                      </h3>
                      <div className="flex gap-1.5">
                        <button
                          type="button"
                          onClick={() =>
                            void handleCopy("packet-csv", packet.maps_urls_csv)
                          }
                          className="inline-flex h-7 items-center rounded-[8px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-2.5 text-[10.5px] font-bold text-deep-violet transition hover:bg-deep-violet/5 active:translate-y-px"
                        >
                          {copiedKey === "packet-csv" ? copy.copied : copy.copy}
                        </button>
                        <button
                          type="button"
                          onClick={downloadCsv}
                          className="inline-flex h-7 items-center rounded-[8px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-2.5 text-[10.5px] font-bold text-deep-violet transition hover:bg-deep-violet/5 active:translate-y-px"
                        >
                          {copy.packetDownloadCsv}
                        </button>
                      </div>
                    </div>
                    <pre className="mt-2 max-h-48 overflow-auto whitespace-pre-wrap break-all rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3 font-sans text-[10.5px] leading-relaxed text-[var(--ui-text)]">
                      {packet.maps_urls_csv}
                    </pre>
                  </div>

                  <div className="grid gap-3 md:grid-cols-2">
                    <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-3.5">
                      <h3 className="text-[12px] font-bold text-[var(--ui-text)]">
                        {copy.packetManifest}
                      </h3>
                      <dl className="mt-2 space-y-1 text-[11px]">
                        {manifestRows.map(([key, value]) => (
                          <div key={key} className="flex gap-2">
                            <dt className="w-[150px] shrink-0 font-semibold text-[var(--ui-ink-2)]">
                              {key}
                            </dt>
                            <dd className="min-w-0 break-all text-[var(--ui-text)]">
                              {String(value)}
                            </dd>
                          </div>
                        ))}
                      </dl>
                    </div>
                    <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-3.5">
                      <h3 className="text-[12px] font-bold text-[var(--ui-text)]">
                        {copy.packetSubmission}
                      </h3>
                      <ul className="mt-2 space-y-1 text-[11px] text-[var(--ui-text)]">
                        {Object.entries(packet.submission_log).filter(
                          ([, value]) =>
                            value !== null && value !== undefined && value !== "",
                        ).length === 0 ? (
                          <li className="text-[var(--ui-ink-2)]">
                            {copy.packetEmptyLog}
                          </li>
                        ) : (
                          Object.entries(packet.submission_log)
                            .filter(
                              ([, value]) =>
                                value !== null &&
                                value !== undefined &&
                                value !== "",
                            )
                            .map(([key, value]) => (
                              <li key={key} className="flex gap-2">
                                <span className="w-[130px] shrink-0 font-semibold text-[var(--ui-ink-2)]">
                                  {key}
                                </span>
                                <span className="min-w-0 break-words">
                                  {String(value)}
                                </span>
                              </li>
                            ))
                        )}
                      </ul>
                    </div>
                  </div>

                  <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-3.5">
                    <h3 className="text-[12px] font-bold text-[var(--ui-text)]">
                      {copy.packetReminders}
                    </h3>
                    <ul className="mt-2 space-y-1 text-[11px] text-[var(--ui-text)]">
                      {packet.recheck_reminders.map((item) => (
                        <li key={item.weeks} className="flex flex-wrap gap-2">
                          <span className="font-semibold text-[var(--ui-ink-2)]">
                            {new Date(item.due_at).toLocaleDateString(
                              locale === "ar" ? "ar-SA-u-nu-latn" : "en-US",
                              { dateStyle: "medium" },
                            )}
                          </span>
                          <span>{item.label}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                </div>
              )}
            </section>

            <div className="grid gap-3 md:grid-cols-2">
              <section className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-4 sm:p-5">
                <h2 className="text-[13.5px] font-bold tracking-tight text-[var(--ui-text)]">
                  {copy.checklistTitle}
                </h2>
                <ol className="mt-3 space-y-2">
                  {guide.checklist.map((item, index) => (
                    <li key={item} className="flex gap-2.5 text-[11.5px] leading-relaxed text-[var(--ui-ink-2)]">
                      <span className="mt-0.5 inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-deep-violet text-[10px] font-bold text-white">
                        {index + 1}
                      </span>
                      <span>{item}</span>
                    </li>
                  ))}
                </ol>
              </section>
              <section className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-4 sm:p-5">
                <h2 className="text-[13.5px] font-bold tracking-tight text-[var(--ui-text)]">
                  {copy.notesTitle}
                </h2>
                <ul className="mt-3 space-y-2">
                  {guide.notes.map((note) => (
                    <li
                      key={note}
                      className="flex gap-2 text-[11.5px] leading-relaxed text-[var(--ui-ink-2)] before:mt-[6px] before:h-1.5 before:w-1.5 before:shrink-0 before:rounded-full before:bg-deep-violet"
                    >
                      <span>{note}</span>
                    </li>
                  ))}
                </ul>
              </section>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3">
              <Link
                href={backHref ?? "/dashboard/guard#brand-protection"}
                className="inline-flex h-8 items-center rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 text-[11.5px] font-bold text-deep-violet hover:bg-[var(--ui-sunken)]"
              >
                ← {backHref ? (locale === "ar" ? "رجوع إلى التنبيهات والحالات" : "Back to Alerts & cases") : copy.backToGuard}
              </Link>
              <a
                href={guide.form_url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex h-8 items-center rounded-[8px] bg-deep-violet px-3 text-[11.5px] font-bold text-white transition hover:bg-deep-violet/90 active:translate-y-px"
              >
                {websiteGuide ? copy.safeBrowsingCta : copy.bottomCta} ↗
              </a>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
