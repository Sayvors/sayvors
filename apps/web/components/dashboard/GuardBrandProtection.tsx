"use client";

import { type ReactNode, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { apiFetch } from "@/lib/api-rag";
import { GUARD_COUNTRY_CODES, guardCountryLabel } from "@/lib/guard-countries";
import {
  classifyScanError,
  formatGuardValue,
  guardValueCanonical,
  isEmptyGuardValue,
  summarizeScanError,
} from "@/lib/guard-format";
import { mapsPlaceUrl } from "@/lib/google-links";
import { resolveMediaUrl } from "@/lib/media-url";
import { useI18n } from "@/lib/i18n/I18nProvider";

interface GuardBrand {
  id: string;
  name: string;
  region_code: string;
  center_lat: number | null;
  center_lng: number | null;
  radius_meters: number;
  official_domains: string[];
  approved_domains?: string[];
  website_scan_enabled?: boolean;
  website_scan_available?: boolean;
  media_scan_available?: boolean;
  region_codes?: string[];
  alert_email: string | null;
  scan_enabled: boolean;
  scan_interval_hours: number;
  last_scan_at: string | null;
  next_scan_at: string | null;
  last_scan_error: string | null;
  consecutive_failures: number;
  places_configured: boolean;
  free_fallback_enabled?: boolean;
}

interface BrandKeyword {
  id: string;
  keyword: string;
  language: string | null;
  enabled: boolean;
  created_at: string;
}

interface WhitelistLocation {
  id: string;
  place_id: string;
  channel_id: string | null;
  official_name: string | null;
  official_phone: string | null;
  official_website: string | null;
  address: string | null;
  source: string;
  is_active: boolean;
  validation_status?: string;
  last_validated_at?: string | null;
  removable: boolean;
}

interface BrandScanAlert {
  id?: string | null;
  type?: string | null;
  place_id?: string | null;
  name?: string | null;
}

interface BrandScan {
  id: string;
  source: string;
  status: string;
  queries: number;
  candidates: number;
  website_queries?: number;
  website_candidates?: number;
  alerts_created: number;
  alerts: BrandScanAlert[];
  error: string | null;
  website_error?: string | null;
  created_at: string;
}

interface AlertRow {
  id: string;
  alert_type: "FAKE_LISTING" | "DATA_TAMPERED" | string;
  status: "OPEN" | "REPORTED" | "RESOLVED" | "IGNORED" | string;
  place_id: string;
  channel_id: string | null;
  guard_change_id: string | null;
  listing_name: string | null;
  address: string | null;
  google_maps_uri: string | null;
  website_url?: string | null;
  report_url: string;
  detected_value: Record<string, unknown>;
  expected_value: Record<string, unknown>;
  severity: string;
  confidence: number | null;
  source?: string;
  source_keyword: string | null;
  scan_id?: string | null;
  first_seen_at: string;
  last_seen_at: string;
  reported_at: string | null;
  resolved_at: string | null;
  notes: string | null;
  submitted_at?: string | null;
  case_id?: string | null;
  submission_channel?: string | null;
  outcome?: string | null;
}

interface BrandOverview {
  brand: GuardBrand;
  keywords: BrandKeyword[];
  whitelist: WhitelistLocation[];
  scans: BrandScan[];
  alerts_summary: {
    total: number;
    open: number;
    open_fake: number;
    open_tampered: number;
    open_website?: number;
  };
}

interface AlertsResponse {
  items: AlertRow[];
  total: number;
  limit: number;
  offset: number;
}

const PLACE_ID_FINDER_URL =
  "https://developers.google.com/maps/documentation/places/web-service/place-id";
const WEBSITE_ALERT_TYPES = [
  "LOOKALIKE_DOMAIN",
  "WEBSITE_IMPERSONATION",
  "UNAUTHORIZED_AGENT_SITE",
  "UNEXPECTED_SUBDOMAIN",
];
const REGISTRAR_LOOKUP_URL = "https://lookup.icann.org/en/lookup?q=";

const CARD_CLASS =
  "rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-4 shadow-[0_16px_40px_-36px_rgba(26,18,48,0.5)] sm:p-5 dark:shadow-none";
const INNER_CARD_CLASS =
  "rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/35 p-4";
const PRIMARY_BUTTON =
  "inline-flex h-8 items-center justify-center rounded-[8px] bg-deep-violet px-3 text-[11.5px] font-bold text-white transition hover:bg-deep-violet/90 active:translate-y-px disabled:opacity-50";
const SECONDARY_BUTTON =
  "inline-flex h-8 items-center justify-center rounded-[8px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-3 text-[11.5px] font-bold text-[var(--ui-text)] transition hover:bg-[var(--ui-sunken)] active:translate-y-px disabled:opacity-50";
const FIELD_LABEL =
  "block text-[11px] font-bold tracking-[0.01em] text-[var(--ui-text)]";
const FIELD_HINT = "mt-1 block text-[10.5px] font-normal leading-relaxed text-[var(--ui-ink-2)]";

const COPY = {
  en: {
    eyebrow: "BRAND PROTECTION",
    title: "Brand protection — fake listings, websites & unauthorized edits",
    sub: "Sayvors watches Google Places for other listings using your brand name, checks the web for lookalike or impersonation websites, and alerts you when an official branch's name, phone or website changes.",
    loading: "Loading brand protection…",
    loadFailed: "Could not load brand protection.",
    retry: "Retry",
    openConfig: "Brand configuration",
    openAddBranch: "Add official branch",
    closeDialog: "Close",
    notSet: "Not set",
    noDomains: "None yet",
    configSaved: "Brand configuration saved.",
    placesOff:
      "Google Places API and the free Maps fallback are disabled on this deployment. Google listing checks are skipped; website protection and brand configuration still work. Set GOOGLE_PLACES_API_KEY on the server to enable listing scans.",
    placesOffFallback:
      "Google Places API is not configured on this deployment. Listing scans will use the free Google Maps estimate fallback — fewer details (no phone/website) and less reliable. Add GOOGLE_PLACES_API_KEY for official Google Places data.",
    fallbackActive:
      "Using the free Google Maps estimate fallback for listing checks. Add GOOGLE_PLACES_API_KEY for official Google Places results.",
    howTitle: "How brand protection works",
    howSteps: [
      "Set your brand name, official/partner domains and search keywords/aliases in Configuration below.",
      "Your official branches are the connected Google locations plus any branch you add manually. Listings using your brand name that are not on this list are treated as suspicious.",
      "Sayvors scans Google Places, the web (public search + certificate transparency) and new photos in your connected Google locations' gallery and reviews on your schedule, or manually when you click Scan now. Existing photos are baselined on the first sync; only newly added photos are checked. Each scan is saved under Scans & results.",
      "Review alerts in the Alerts & cases tab. Report fake listings or unauthorized edits to Google, suspicious photos through the photo report guide, or suspicious websites to Google Safe Browsing and the registrar/host yourself, then mark the alert reported or resolved. Nothing is auto-deleted or auto-reported.",
    ],
    howFootnote:
      "Sayvors never reports on your behalf. You review each alert and decide what to submit.",
    openFake: "Open fake listings",
    openTampered: "Open unauthorized edits",
    openWebsiteRisks: "Open website risks",
    branchesTitle: "Official branches under your brand",
    branchesHint:
      "Connected Google locations are added automatically as official branches. Add official branches that are not connected to Sayvors yet so they are protected and never flagged as fake.",
    branchesCountOne: "1 official branch",
    branchesCountMany: "{n} official branches",
    validateBranches: "Validate branches",
    validatingBranches: "Validating…",
    branchesValidated:
      "{n} branch(es) checked: {valid} valid, {notFound} not found, {moved} moved.",
    branchStatusValid: "Valid",
    branchStatusNotFound: "Not found on Google",
    branchStatusMoved: "Moved",
    branchesEmpty:
      "No official branches yet. Connect a Google location or add one manually below.",
    setupTitle: "Finish your brand setup",
    setupHint:
      "Prefilled from your workspace and connected Google branches. Complete these to get useful scans.",
    setupName: "Confirm your brand name",
    setupBranches: "Connect or add at least one official branch",
    setupDomains: "Add your official domains",
    setupEmail: "Set an alert email",
    setupScan: "Run your first scan",
    setupDetectedDomains: "Detected from branches",
    setupUseDetected: "Use detected domains",
    connected: "Connected Google branch",
    manual: "Added manually",
    remove: "Remove",
    removeBranchAria: "Remove official branch {name}",
    placeIdShort: "Place ID",
    addBranchTitle: "Add a new official branch",
    addBranchHow:
      "To find the branch's Google Place ID, open Google's Place ID Finder, search the branch name and address, then copy the Place ID that starts with “ChIJ”.",
    placeIdFinder: "Open Google Place ID Finder",
    placeIdLabel: "Google Place ID (required)",
    placeIdPh: "e.g. ChIJ...",
    officialNameLabel: "Official name",
    officialNamePh: "Branch name on Google",
    officialPhoneLabel: "Official phone",
    officialPhonePh: "e.g. +966 5X XXX XXXX",
    officialWebsiteLabel: "Official website",
    officialWebsitePh: "https://example.com",
    addBranch: "Add official branch",
    branchAdded: "Official branch added.",
    branchRemoved: "Official branch removed.",
    configTitle: "Brand configuration",
    configHint:
      "Tell Sayvors who your brand is, where alerts go, and how often to scan Google. Your brand name is always searched automatically — extra search names below are optional.",
    settingsTitle: "Brand details",
    brandName: "Brand / business name",
    alertEmail: "Alert email",
    alertEmailHint:
      "New alerts appear in the dashboard and are also queued to this address when email delivery is configured on the server.",
    domains: "Official website domains (comma separated)",
    domainsHint: "Websites on these domains are treated as official and never flagged by website protection.",
    approvedDomains: "Approved partner / agency domains (comma separated)",
    approvedDomainsHint:
      "Partner or agency websites allowed to represent your brand. They are never flagged as impersonation and are ignored in website alerts.",
    websiteProtection: "Website protection",
    websiteProtectionHint:
      "Searches public web results and certificate-transparency logs for lookalike domains and impersonation pages, then checks a bounded number of pages safely.",
    websiteOff: "Website protection is off for this brand.",
    searchCountries: "Search countries",
    searchCountriesHint:
      "Brand protection searches worldwide by default with no area or radius limit. Add specific countries below to limit scans to them — each selected country runs every keyword separately.",
    worldwide: "Worldwide",
    addCountry: "Add country…",
    addCountryAria: "Add a search country",
    removeCountryAria: "Remove {name}",
    scanEstimate:
      "Up to {queries} search queries per scan ({keywords} keyword(s) × {countries}).",
    interval: "Scan every",
    hours: "{n} hours",
    scanEnabled: "Scheduled scanning",
    save: "Save settings",
    saving: "Saving…",
    saved: "Brand settings saved.",
    keywordsTitle: "Extra search names",
    keywordsHint:
      "Your brand name is always searched. Add only other names someone might use on a Google listing: Arabic or English translations, abbreviations, or common misspellings. Each extra name adds one Google Places query per scan.",
    keywordsEmpty: "No extra names yet. Your brand name alone is already searched.",
    alwaysSearched: "Always searched",
    keywordInputAria: "New extra search name or alias",
    keywordPh: "e.g. تمكين HR or Tamkeen",
    addKeyword: "Add name",
    keywordAdded: "Extra search name added.",
    keywordRemoved: "Extra search name removed.",
    scansTitle: "Scans & results",
    scansHint:
      "Each scan searches Google Places with your keywords, checks the web for lookalike or impersonation websites, compares results with your official branches/domains, and records new alerts below.",
    scanNow: "Scan now",
    scanning: "Scanning…",
    scanFailed: "Brand scan failed.",
    scanNotConfigured: "No brand protection search provider is configured.",
    scanQueued:
      "Scan finished: {q} query(s), {c} candidate(s) checked, {a} new alert(s).",
    lastScan: "Last scan",
    nextScan: "Next scan",
    scanEvery: "Scan schedule",
    notScannedYet: "Not scanned yet",
    never: "Never",
    scheduleOffValue: "Off",
    scheduledOff:
      "Scheduled scanning is off. Turn it on in Brand settings or run a manual scan.",
    scheduleUnavailable:
      "Scanning is unavailable until Google or website protection is configured.",
    scansEmpty: "No scans yet. Run Scan now to check Google and the web.",
    scansPerPage: "Rows per page",
    scansShowing: "Showing {from}–{to} of {total}",
    scansPageOf: "Page {page} of {pages}",
    scansPrev: "Previous",
    scansNext: "Next",
    scansPaginationAria: "Scan history pages",
    scanWhen: "When",
    scanSource: "Trigger",
    scanStatus: "Status",
    scanQueries: "Queries",
    scanCandidates: "Candidates",
    scanNewAlerts: "New alerts",
    scanResult: "Result",
    sourceManual: "Manual",
    sourceScheduled: "Scheduled",
    sourceMcp: "MCP",
    sourceManualCheck: "Manual check (UI)",
    sourceScheduledCheck: "Scheduled check",
    sourceMcpCheck: "MCP check",
    detectedOriginLabel: "Where it came from",
    originMerchantEdit: "Merchant profile changed between checks",
    originConsumerView: "Google Maps shows a different value from your profile",
    originPendingEdit: "Pending edit reported by Google",
    originDiffMask: "Google flagged a difference on Google Maps",
    originListingChanged: "Official branch listing changed on Google",
    originUnknown: "Detected change",
    originNote:
      "Google does not say who made the edit (Business Profile UI, API/partner or another source). Sayvors shows what changed and which check detected it.",
    changesCountOne: "1 field changed",
    changesCountMany: "{n} fields changed",
    pendingFlagsCount: "{n} Google edit flag(s)",
    pendingEditFlag: "Pending edit",
    diffMaskFlag: "Maps difference",
    beforeLabel: "Before",
    afterLabel: "Now",
    showFullValue: "Show full value",
    showLessValue: "Show less",
    valueNotPublished: "Google has not published the new value yet.",
    hoursAllDay: "Open 24 hours",
    hoursClosed: "Closed",
    scanErrDbClosed: "Database connection dropped during the scan — it will retry.",
    scanErrTimeout: "The scan timed out before finishing.",
    statusOk: "Completed",
    statusFailed: "Failed",
    scanResultClean: "No new alerts",
    scanResultAlerts: "{n} new alert(s)",
    scanDetails: "Details",
    viewScanDetails: "View details",
    alertsTitle: "Suspicious listings, websites & edits",
    alertsHint:
      "Suspected fake listings, lookalike/impersonation websites using your brand, and unauthorized changes to official branches. Report manually; Sayvors never auto-reports.",
    actionsInfoTitle: "Alert actions",
    actionsInfo:
      "For Google listings, Open on Google Maps shows the exact listing and Open Google report form opens Google's form. For websites, Open website opens the page, Report to Google Safe Browsing opens the phishing report form, and Registrar lookup finds the domain registrar/abuse contact. Mark reported records that you reported it; Mark resolved closes it; whitelisting an official branch or partner website ignores future alerts.",
    tipGoogleMaps: "Opens this exact place on Google Maps in a new tab",
    tipGoogleReport:
      "Opens Google's Business Redressal Complaint Form in a new tab — you submit the report yourself",
    tipWebsiteOpen: "Opens this website in a new tab — verify it yourself before reporting",
    tipWebsiteReport:
      "Opens Google Safe Browsing phishing report form in a new tab — you submit the report yourself",
    tipRegistrar: "Look up the domain registrar and abuse contact at ICANN Lookup",
    copyDomain: "Copy domain",
    domainCopied: "Domain copied.",
    tipMarkReported: "Mark this alert as reported and keep it on record",
    tipMarkResolved: "Mark this alert as handled/resolved",
    tipWhitelist:
      "This listing is actually your official branch — add it to the whitelist and stop future alerts",
    tipWebsiteWhitelist:
      "This website is actually your official or partner site — add it to approved domains and stop future alerts",
    tipViewChanges: "Open this branch's dedicated page with its profile snapshot, change history and alerts",
    openBranchPage: "Open location page",
    openBranchPageAria: "Open Guard location page for {name}",
    selectAlertAria: "Select {name}",
    selectAll: "Select all",
    clearSelection: "Clear selection",
    selectedCount: "{n} selected",
    bulkHint: "Select alerts to apply an action to several at once.",
    bulkReported: "{n} alert(s) marked reported.",
    bulkResolved: "{n} alert(s) marked resolved.",
    bulkWhitelisted: "{n} listing(s) whitelisted as official branches.",
    bulkWhitelistedWebsites: "{n} website(s) added to approved domains.",
    bulkPartial: "{m} skipped (already handled or not eligible).",
    filterType: "Type",
    filterStatus: "Status",
    all: "All",
    open: "Open",
    reported: "Reported",
    resolved: "Resolved",
    ignored: "Ignored",
    noAlerts: "No suspicious listings, websites or unauthorized edits yet.",
    noAlertsFiltered: "No alerts match these filters.",
    fakeListing: "Suspected fake listing",
    duplicateListing: "Duplicate listing",
    reviewAnomaly: "Review anomaly",
    mediaAlert: "Suspicious photo",
    mediaEvidence: "Photo evidence",
    mediaSourceGallery: "Google gallery/profile photo",
    mediaSourceReview: "Customer review photo",
    mediaCategories: "What the photo appears to contain",
    mediaConfidence: "Detection confidence",
    mediaFingerprint: "Photo SHA-256",
    mediaSummary: "Summary",
    mediaReasons: "Reasons",
    previewWithheld: "Preview withheld: sensitive category",
    branchLabel: "Branch",
    severityHigh: "High",
    severityMedium: "Medium",
    severityLow: "Low",
    ignoreMedia: "Ignore photo",
    tipIgnoreMedia:
      "Ignore this photo and suppress future alerts for identical content",
    deleteMedia: "Delete from Google gallery",
    tipDeleteMedia:
      "Deletes this photo from your connected Google Business Profile gallery. Runs only when you click it.",
    deleteMediaConfirm:
      "Delete this photo from your Google Business Profile gallery using the connected Google account? This cannot be undone.",
    confirmDelete: "Delete photo",
    cancel: "Cancel",
    mediaDeleted: "Photo deleted from your Google gallery and the alert is resolved.",
    mediaDeleteReviewHint:
      "Review photos can only be removed by Google after you report them.",
    mediaCategoryLabels: {
      spam_contact: "Spam / contact details",
      scam_fraud: "Scam, spam or fraud",
      impersonation: "Brand impersonation",
      abusive_hate: "Abusive or hateful content",
      nsfw: "Nudity or sexual content",
      illegal_goods: "Illegal goods or content",
    } as Record<string, string>,
    tampered: "Unauthorized edit",
    lookalike: "Lookalike domain",
    impersonation: "Impersonation website",
    agentSite: "Unauthorized agent site",
    unexpectedSubdomain: "Unexpected subdomain",
    googleMaps: "Open on Google Maps",
    googleReport: "Open Google report form",
    reportGuide: "Report guide",
    openWebsite: "Open website",
    reportSafeBrowsing: "Report to Google Safe Browsing",
    findRegistrar: "Registrar lookup",
    markReported: "Mark reported",
    markResolved: "Mark resolved",
    caseAdd: "Record submission",
    caseEdit: "Edit submission",
    caseCancel: "Close",
    caseRecorded: "Submission recorded",
    caseIdLabel: "Case / ticket id",
    caseChannelLabel: "Submitted to",
    caseOutcomeLabel: "Outcome",
    caseNone: "Not set",
    caseSave: "Save submission",
    caseSaved: "Submission details saved.",
    caseChannels: {
      google_redressal: "Google Redressal form",
      google_maps_edit: "Google Maps edit",
      safe_browsing: "Safe Browsing",
      registrar: "Registrar / host",
      extortion_form: "Google extortion form",
      other: "Other",
    } as Record<string, string>,
    caseOutcomes: {
      pending: "Pending",
      accepted: "Accepted",
      rejected: "Rejected",
      resolved: "Resolved",
      no_response: "No response",
    } as Record<string, string>,
    whitelistAlert: "This is my official branch",
    websiteWhitelist: "This is my official/partner website",
    viewChanges: "Open location & changes",
    detected: "Suspicious listing",
    expected: "Your official profile",
    websiteEvidence: "Website evidence",
    expectedWebsites: "Your official websites",
    domain: "Domain",
    websiteUrl: "Website URL",
    whyFlagged: "Why it was flagged",
    officialDomains: "Official domains",
    approvedDomainsLabel: "Approved partner domains",
    pageTitle: "Page title",
    pageDescription: "Page description",
    registrar: "Registrar",
    registrarAbuse: "Registrar abuse email",
    domainCreated: "Domain registered",
    domainAge: "Domain age",
    domainAgeDays: "{n} days",
    webRiskStatus: "Google Web Risk",
    webRiskFlagged: "Flagged",
    webRiskClear: "Not flagged",
    finalUrl: "Final URL",
    httpStatus: "HTTP status",
    redirectChain: "Redirects",
    searchQuery: "Search query",
    phone: "Phone",
    website: "Website",
    address: "Address",
    actionFailed: "That action failed.",
    signalLabels: {
      brand_in_domain: "Brand name appears in the domain",
      brand_in_url_path: "Brand name appears in the URL path",
      brand_in_subdomain: "Brand name appears in the subdomain",
      homoglyph_domain: "Domain uses lookalike/homoglyph characters",
      shared_hosting: "Hosted on a free/shared hosting platform",
      typo_domain: "Domain resembles your brand (typo)",
      suspicious_keyword: "Domain contains a suspicious keyword (login/support/secure)",
      multiple_suspicious_keywords: "Domain contains multiple suspicious keywords",
      high_risk_keyword: "Domain contains a high-risk keyword (login/payment/verify)",
      suspicious_tld: "Domain uses a frequently abused TLD",
      hyphenated_domain: "Domain uses hyphenated brand wording",
      brand_mentioned_on_page: "Page mentions your brand",
      brand_in_title: "Brand appears in the page title",
      login_form: "Page contains a login form or password field",
      payment_form: "Page contains payment/card fields",
      otp_form: "Page asks for an OTP/verification code",
      official_claim: "Page claims to be the official website",
      agent_claim: "Page claims to be an official branch/agent/dealer",
      official_phone_found: "Page shows an official phone number",
      official_address_found: "Page shows an official address",
      favicon_matches_official: "Favicon matches your official website",
      page_cloned_from_official: "Page text is similar to your official website",
      newly_registered_domain: "Domain was registered recently (under 90 days)",
      parked_domain: "Domain appears to be parked or for sale",
      no_mx_record: "Domain has no mail (MX) record",
      redirects_to_official: "Website redirects to your official domain",
      web_risk_flagged: "Google Web Risk flags this URL",
      unexpected_official_subdomain: "Subdomain of your official domain found in Certificate Transparency logs",
    } as Record<string, string>,
    automatedChecks: "Automated checks",
  },
  ar: {
    eyebrow: "حماية النشاط",
    title: "حماية النشاط — القوائم المزيفة والمواقع والتعديلات غير المصرح بها",
    sub: "تراقب سيفورز Google Places بحثاً عن قوائم أخرى تستخدم اسم نشاطك، وتفحص الويب بحثاً عن مواقع مشابهة أو منتحلة، وتنبّهك إذا تغيّر اسم أو هاتف أو موقع فرع رسمي.",
    loading: "جارٍ تحميل حماية النشاط…",
    loadFailed: "تعذّر تحميل حماية النشاط.",
    retry: "إعادة المحاولة",
    openConfig: "إعداد العلامة التجارية",
    openAddBranch: "إضافة فرع رسمي",
    closeDialog: "إغلاق",
    notSet: "غير محدد",
    noDomains: "لا يوجد بعد",
    configSaved: "تم حفظ إعداد العلامة التجارية.",
    placesOff:
      "واجهة Google Places وبديل Google Maps المجاني غير مفعّلين على هذا النشر. تُتخطّى فحوصات قوائم Google؛ وتبقى حماية المواقع وإعدادات النشاط تعمل. اضبط GOOGLE_PLACES_API_KEY على الخادم لتفعيل فحوصات القوائم.",
    placesOffFallback:
      "واجهة Google Places غير مهيأة على هذا النشر. سيستخدم المسح بديل تقدير Google Maps المجاني — تفاصيل أقل (بدون الهاتف/الموقع) وموثوقية أقل. أضف GOOGLE_PLACES_API_KEY للحصول على بيانات Google Places الرسمية.",
    fallbackActive:
      "يُستخدم بديل تقدير Google Maps المجاني حالياً. أضف GOOGLE_PLACES_API_KEY للحصول على نتائج Google Places الرسمية.",
    howTitle: "كيف تعمل حماية النشاط",
    howSteps: [
      "اضبط اسم النشاط والنطاقات الرسمية/للشركاء وكلمات البحث والأسماء البديلة في الإعدادات بالأسفل.",
      "الفروع الرسمية هي مواقع Google المتصلة بالإضافة إلى أي فرع تضيفه يدوياً. أي قائمة تستخدم اسم نشاطك وليست ضمن هذه القائمة تُعتبر مشبوهة.",
      "تفحص سيفورز Google Places والويب (بحث عام + سجلات شفافية الشهادات) والصور الجديدة في معرض مواقع Google المتصلة وتقييماتها حسب الجدول، أو يدوياً عند الضغط على «افحص الآن». تُسجَّل الصور الموجودة كخط أساس في أول مزامنة؛ وتُفحص فقط الصور الجديدة. يُحفظ كل فحص في «الفحوصات ونتائجها».",
      "راجع التنبيهات في علامة «التنبيهات والحالات». أبلغ Google أو دليل الإبلاغ عن الصور أو Google Safe Browsing والمسجّل/المستضيف بنفسك، ثم حدّد التنبيه كمُبلَغ أو محلول. لا يتم حذف أو إبلاغ تلقائي.",
    ],
    howFootnote:
      "سيفورز لا يرسل بلاغات نيابة عنك. أنت تراجع كل تنبيه وتقرر ما ترسله.",
    openFake: "قوائم مزيفة مفتوحة",
    openTampered: "تعديلات غير مصرح بها",
    openWebsiteRisks: "مخاطر مواقع مفتوحة",
    branchesTitle: "الفروع الرسمية تحت نشاطك",
    branchesHint:
      "تُضاف مواقع Google المتصلة تلقائياً كفروع رسمية. أضف الفروع الرسمية غير المتصلة بسيفورز بعد حتى تكون محمية ولا تُصنّف كقوائم مزيفة.",
    branchesCountOne: "فرع رسمي واحد",
    branchesCountMany: "{n} فروع رسمية",
    validateBranches: "التحقق من الفروع",
    validatingBranches: "جارٍ التحقق…",
    branchesValidated:
      "تم فحص {n} فرعاً: {valid} سليم، {notFound} غير موجود، {moved} منتقل.",
    branchStatusValid: "سليم",
    branchStatusNotFound: "غير موجود على Google",
    branchStatusMoved: "منتقل",
    branchesEmpty:
      "لا توجد فروع رسمية بعد. اربط موقع Google أو أضف فرعاً يدوياً بالأسفل.",
    setupTitle: "أكمل إعداد علامتك",
    setupHint:
      "معبأة من مساحة عملك وفروع Google المتصلة. أكملها لتحصل على فحوصات مفيدة.",
    setupName: "أكّد اسم علامتك",
    setupBranches: "اربط أو أضف فرعاً رسمياً واحداً على الأقل",
    setupDomains: "أضف نطاقاتك الرسمية",
    setupEmail: "حدّد بريد التنبيهات",
    setupScan: "شغّل أول فحص",
    setupDetectedDomains: "نطاقات مكتشفة من الفروع",
    setupUseDetected: "استخدام النطاقات المكتشفة",
    connected: "فرع Google متصل",
    manual: "مضاف يدوياً",
    remove: "إزالة",
    removeBranchAria: "إزالة الفرع الرسمي {name}",
    placeIdShort: "المعرّف",
    addBranchTitle: "إضافة فرع رسمي جديد",
    addBranchHow:
      "لمعرفة معرّف Google Place ID للفرع: افتح أداة Google Place ID Finder، وابحث باسم الفرع وعنوانه، ثم انسخ المعرّف الذي يبدأ بـ «ChIJ».",
    placeIdFinder: "فتح أداة Google Place ID Finder",
    placeIdLabel: "معرّف Google Place ID (مطلوب)",
    placeIdPh: "مثال: ChIJ...",
    officialNameLabel: "الاسم الرسمي",
    officialNamePh: "اسم الفرع على Google",
    officialPhoneLabel: "الهاتف الرسمي",
    officialPhonePh: "مثال: ‎+966 5X XXX XXXX",
    officialWebsiteLabel: "الموقع الرسمي",
    officialWebsitePh: "https://example.com",
    addBranch: "إضافة فرع رسمي",
    branchAdded: "تمت إضافة الفرع الرسمي.",
    branchRemoved: "تمت إزالة الفرع الرسمي.",
    configTitle: "إعداد العلامة التجارية",
    configHint:
      "أخبر سيفورز باسم نشاطك، وأين تُرسل التنبيهات، وكم مرة تفحص Google. يُبحث عن اسم نشاطك تلقائياً دائماً — الأسماء الإضافية بالأسفل اختيارية.",
    settingsTitle: "بيانات النشاط",
    brandName: "اسم النشاط / العلامة",
    alertEmail: "بريد التنبيهات",
    alertEmailHint:
      "تظهر التنبيهات الجديدة في لوحة التحكم وتُضاف أيضاً إلى هذا البريد عند تهيئة إرسال البريد على الخادم.",
    domains: "نطاقات الموقع الرسمي (مفصولة بفاصلة)",
    domainsHint: "تُعتبر المواقع على هذه النطاقات رسمية ولا تُصنّفها حماية المواقع كمواقع منتحلة.",
    approvedDomains: "نطاقات الشركاء / الوكلاء المعتمدين (مفصولة بفاصلة)",
    approvedDomainsHint:
      "مواقع الشركاء أو الوكلاء المسموح لها بتمثيل نشاطك. لا تُصنّف كمواقع منتحلة وتُستثنى من تنبيهات المواقع.",
    websiteProtection: "حماية المواقع",
    websiteProtectionHint:
      "تبحث في نتائج الويب العامة وسجلات شفافية الشهادات عن نطاقات مشابهة وصفحات انتحال، ثم تفحص عدداً محدوداً من الصفحات بطريقة آمنة.",
    websiteOff: "حماية المواقع متوقفة لهذا النشاط.",
    searchCountries: "دول البحث",
    searchCountriesHint:
      "تبحث حماية النشاط في جميع أنحاء العالم افتراضياً بدون حد للمساحة أو النطاق. أضف دولاً محددة بالأسفل لتقييد البحث بها — كل دولة مختارة تُشغّل كل كلمة بحث بشكل منفصل.",
    worldwide: "جميع أنحاء العالم",
    addCountry: "إضافة دولة…",
    addCountryAria: "إضافة دولة للبحث",
    removeCountryAria: "إزالة {name}",
    scanEstimate:
      "حتى {queries} استعلام بحث في كل فحص ({keywords} كلمة × {countries}).",
    interval: "المسح كل",
    hours: "{n} ساعة",
    scanEnabled: "المسح المجدول",
    save: "حفظ الإعدادات",
    saving: "جارٍ الحفظ…",
    saved: "تم حفظ إعدادات النشاط.",
    keywordsTitle: "أسماء بحث إضافية",
    keywordsHint:
      "يُبحث عن اسم نشاطك تلقائياً دائماً. أضف فقط أسماء أخرى قد يستخدمها أحدهم في قائمة Google: ترجمة عربية أو إنجليزية، اختصار، أو خطأ شائع. كل اسم إضافي يضيف استعلام Google Places واحداً في كل فحص.",
    keywordsEmpty: "لا توجد أسماء إضافية بعد. اسم نشاطك وحده يُبحث عنه تلقائياً.",
    alwaysSearched: "يُبحث دائماً",
    keywordInputAria: "اسم بحث إضافي أو اسم بديل جديد",
    keywordPh: "مثال: تمكين HR أو Tamkeen",
    addKeyword: "إضافة اسم",
    keywordAdded: "تمت إضافة اسم البحث الإضافي.",
    keywordRemoved: "تمت إزالة اسم البحث الإضافي.",
    scansTitle: "الفحوصات ونتائجها",
    scansHint:
      "يبحث كل فحص في Google Places بكلماتك، ويفحص الويب بحثاً عن مواقع مشابهة أو منتحلة، ويقارن النتائج بالفروع والنطاقات الرسمية، ويسجّل التنبيهات الجديدة بالأسفل.",
    scanNow: "افحص الآن",
    scanning: "جارٍ الفحص…",
    scanFailed: "فشل فحص النشاط.",
    scanNotConfigured: "لا يوجد مزوّد بحث لحماية النشاط مهيأ.",
    scanQueued:
      "اكتمل الفحص: {q} استعلام، {c} نتيجة مفحوصة، {a} تنبيه جديد.",
    lastScan: "آخر فحص",
    nextScan: "الفحص القادم",
    scanEvery: "جدول الفحص",
    notScannedYet: "لم يُفحص بعد",
    never: "أبداً",
    scheduleOffValue: "متوقف",
    scheduledOff:
      "المسح المجدول متوقف. فعّله من إعدادات النشاط أو شغّل فحصاً يدوياً.",
    scheduleUnavailable:
      "المسح غير متاح حتى يتم ضبط Google أو حماية المواقع.",
    scansEmpty: "لا توجد فحوصات بعد. اضغط «افحص الآن» لفحص Google والويب.",
    scansPerPage: "الصفوف في الصفحة",
    scansShowing: "عرض {from}–{to} من {total}",
    scansPageOf: "صفحة {page} من {pages}",
    scansPrev: "السابق",
    scansNext: "التالي",
    scansPaginationAria: "صفحات سجل الفحص",
    scanWhen: "الوقت",
    scanSource: "المصدر",
    scanStatus: "الحالة",
    scanQueries: "الاستعلامات",
    scanCandidates: "النتائج",
    scanNewAlerts: "تنبيهات جديدة",
    scanResult: "النتيجة",
    sourceManual: "يدوي",
    sourceScheduled: "مجدول",
    sourceMcp: "MCP",
    sourceManualCheck: "فحص يدوي (الواجهة)",
    sourceScheduledCheck: "فحص مجدول",
    sourceMcpCheck: "فحص عبر MCP",
    detectedOriginLabel: "مصدر التغيير",
    originMerchantEdit: "تغيّر ملف التاجر بين الفحوصات",
    originConsumerView: "Google Maps يعرض قيمة مختلفة عن ملفك",
    originPendingEdit: "تعديل معلّق أبلغ عنه Google",
    originDiffMask: "Google أشار إلى اختلاف في Google Maps",
    originListingChanged: "تغيّرت قائمة الفرع الرسمي على Google",
    originUnknown: "تغيير مكتشف",
    originNote:
      "Google لا يفصح عن من أجرى التعديل (واجهة Business Profile أو API/شريك أو مصدر آخر). سيفورز يعرض ما تغيّر وأي فحص اكتشفه.",
    changesCountOne: "تغيّر حقل واحد",
    changesCountMany: "عدد الحقول المتغيرة: {n}",
    pendingFlagsCount: "{n} إشارة تعديل من Google",
    pendingEditFlag: "تعديل معلّق",
    diffMaskFlag: "اختلاف في Maps",
    beforeLabel: "قبل",
    afterLabel: "الآن",
    showFullValue: "عرض القيمة كاملة",
    showLessValue: "عرض أقل",
    valueNotPublished: "Google لم ينشر القيمة الجديدة بعد.",
    hoursAllDay: "مفتوح 24 ساعة",
    hoursClosed: "مغلق",
    scanErrDbClosed: "انقطع اتصال قاعدة البيانات أثناء الفحص — ستُعاد المحاولة.",
    scanErrTimeout: "انتهت مهلة الفحص قبل اكتماله.",
    statusOk: "مكتمل",
    statusFailed: "فشل",
    scanResultClean: "لا توجد تنبيهات جديدة",
    scanResultAlerts: "{n} تنبيه جديد",
    scanDetails: "التفاصيل",
    viewScanDetails: "عرض التفاصيل",
    alertsTitle: "القوائم والمواقع والتعديلات المشبوهة",
    alertsHint:
      "قوائم مزيفة محتملة، ومواقع مشابهة أو منتحلة تستخدم اسم نشاطك، وتغييرات غير مصرح بها على الفروع الرسمية. أبلغ يدوياً؛ سيفورز لا يرسل بلاغات تلقائياً.",
    actionsInfoTitle: "إجراءات التنبيه",
    actionsInfo:
      "لقوائم Google: «فتح في Google Maps» يعرض القائمة المحددة، و«فتح نموذج بلاغ Google» يفتح نموذج Google. للمواقع: «فتح الموقع» يعرض الصفحة، و«الإبلاغ إلى Google Safe Browsing» يفتح نموذج التصيّد، و«بحث المسجّل» يجد جهة الاتصال للمسجّل/المستضيف. «تحديد كمُبلَغ» يسجّل أنك أبلغت؛ «تحديد كمحلول» يغلقه؛ إضافة الفرع أو الموقع الرسمي/الشريك للقائمة البيضاء تتجاهل التنبيهات المستقبلية.",
    tipGoogleMaps: "يفتح هذا الموقع تحديداً في Google Maps في تبويب جديد",
    tipGoogleReport:
      "يفتح نموذج شكوى Google Business في تبويب جديد — أنت ترسل البلاغ بنفسك",
    tipWebsiteOpen: "يفتح هذا الموقع في تبويب جديد — تحقق منه بنفسك قبل الإبلاغ",
    tipWebsiteReport:
      "يفتح نموذج الإبلاغ عن التصيّد في Google Safe Browsing — أنت ترسل البلاغ بنفسك",
    tipRegistrar: "ابحث عن مسجّل النطاق وجهة اتصال الإساءة عبر ICANN Lookup",
    copyDomain: "نسخ النطاق",
    domainCopied: "تم نسخ النطاق.",
    tipMarkReported: "حدّد هذا التنبيه كمُبلَغ مع إبقائه في السجل",
    tipMarkResolved: "حدّد هذا التنبيه كمُعالَج/محلول",
    tipWhitelist:
      "هذه القائمة فرعك الرسمي فعلاً — أضفها للقائمة البيضاء لإيقاف التنبيهات المستقبلية",
    tipWebsiteWhitelist:
      "هذا الموقع موقعك الرسمي أو موقع شريك فعلاً — أضفه للنطاقات المعتمدة لإيقاف التنبيهات المستقبلية",
    tipViewChanges: "افتح صفحة هذا الفرع المخصصة مع لقطة الملف وسجل التغييرات والتنبيهات",
    openBranchPage: "صفحة الموقع",
    openBranchPageAria: "فتح صفحة الحارس للموقع {name}",
    selectAlertAria: "تحديد {name}",
    selectAll: "تحديد الكل",
    clearSelection: "إلغاء التحديد",
    selectedCount: "{n} محدّد",
    bulkHint: "حدّد التنبيهات لتطبيق إجراء على عدة عناصر معاً.",
    bulkReported: "تم تحديد {n} تنبيه كمُبلَغ.",
    bulkResolved: "تم تحديد {n} تنبيه كمحلول.",
    bulkWhitelisted: "تمت إضافة {n} قائمة كفروع رسمية.",
    bulkWhitelistedWebsites: "تمت إضافة {n} موقع إلى النطاقات المعتمدة.",
    bulkPartial: "تم تخطي {m} (مُعالَج مسبقاً أو غير مؤهل).",
    filterType: "النوع",
    filterStatus: "الحالة",
    all: "الكل",
    open: "مفتوح",
    reported: "تم الإبلاغ",
    resolved: "تم الحل",
    ignored: "متجاهل",
    noAlerts: "لا توجد قوائم أو مواقع مشبوهة أو تعديلات غير مصرح بها بعد.",
    noAlertsFiltered: "لا توجد تنبيهات تطابق هذه الفلاتر.",
    fakeListing: "قائمة مزيفة محتملة",
    duplicateListing: "قائمة مكررة",
    reviewAnomaly: "خلل في التقييمات",
    mediaAlert: "صورة مشبوهة",
    mediaEvidence: "أدلة الصورة",
    mediaSourceGallery: "صورة من معرض/ملف Google",
    mediaSourceReview: "صورة مرفقة بتقييم عميل",
    mediaCategories: "ما يبدو أنه في الصورة",
    mediaConfidence: "درجة الثقة في التصنيف",
    mediaFingerprint: "بصمة الصورة SHA-256",
    mediaSummary: "الملخص",
    mediaReasons: "الأسباب",
    previewWithheld: "تم حجب المعاينة: تصنيف حساس",
    branchLabel: "الفرع",
    severityHigh: "عالٍ",
    severityMedium: "متوسط",
    severityLow: "منخفض",
    ignoreMedia: "تجاهل الصورة",
    tipIgnoreMedia:
      "تجاهل هذه الصورة ومنع تنبيهات مماثلة لنفس المحتوى مستقبلاً",
    deleteMedia: "حذف من معرض Google",
    tipDeleteMedia:
      "يحذف هذه الصورة من معرض Google Business Profile المتصل. يُنفَّذ فقط عند الضغط عليه.",
    deleteMediaConfirm:
      "حذف هذه الصورة من معرض Google Business Profile باستخدام حساب Google المتصل؟ لا يمكن التراجع عن هذا الإجراء.",
    confirmDelete: "حذف الصورة",
    cancel: "إلغاء",
    mediaDeleted: "تم حذف الصورة من معرض Google وحُلّ التنبيه.",
    mediaDeleteReviewHint:
      "صور التقييمات لا يمكن حذفها إلا بواسطة Google بعد الإبلاغ عنها.",
    mediaCategoryLabels: {
      spam_contact: "بيانات تواصل / رسائل مزعجة",
      scam_fraud: "احتيال أو نصب أو رسائل مزعجة",
      impersonation: "انتحال هوية العلامة",
      abusive_hate: "محتوى مسيء أو خطاب كراهية",
      nsfw: "عُري أو محتوى جنسي",
      illegal_goods: "سلع أو محتوى غير قانوني",
    } as Record<string, string>,
    tampered: "تعديل غير مصرح به",
    lookalike: "نطاق مشابه",
    impersonation: "موقع انتحال",
    agentSite: "موقع وكيل غير مصرح به",
    unexpectedSubdomain: "نطاق فرعي غير متوقع",
    googleMaps: "فتح في Google Maps",
    googleReport: "فتح نموذج بلاغ Google",
    reportGuide: "دليل الإبلاغ",
    openWebsite: "فتح الموقع",
    reportSafeBrowsing: "الإبلاغ إلى Google Safe Browsing",
    findRegistrar: "بحث المسجّل",
    markReported: "تحديد كمُبلَغ",
    markResolved: "تحديد كمحلول",
    caseAdd: "تسجيل الإرسال",
    caseEdit: "تعديل الإرسال",
    caseCancel: "إغلاق",
    caseRecorded: "تم تسجيل الإرسال",
    caseIdLabel: "رقم القضية / التذكرة",
    caseChannelLabel: "أُرسل إلى",
    caseOutcomeLabel: "النتيجة",
    caseNone: "غير محدد",
    caseSave: "حفظ الإرسال",
    caseSaved: "تم حفظ تفاصيل الإرسال.",
    caseChannels: {
      google_redressal: "نموذج Google Redressal",
      google_maps_edit: "تعديل Google Maps",
      safe_browsing: "Safe Browsing",
      registrar: "المسجّل / المستضيف",
      extortion_form: "نموذج الابتزاز في Google",
      other: "أخرى",
    } as Record<string, string>,
    caseOutcomes: {
      pending: "قيد الانتظار",
      accepted: "مقبول",
      rejected: "مرفوض",
      resolved: "تم الحل",
      no_response: "لا رد",
    } as Record<string, string>,
    whitelistAlert: "هذا فرعي الرسمي",
    websiteWhitelist: "هذا موقعي الرسمي/موقع شريك",
    viewChanges: "فتح الموقع والتغييرات",
    detected: "القائمة المشبوهة",
    expected: "ملفك الرسمي",
    websiteEvidence: "أدلة الموقع",
    expectedWebsites: "مواقعك الرسمية",
    domain: "النطاق",
    websiteUrl: "رابط الموقع",
    whyFlagged: "سبب التصنيف",
    officialDomains: "النطاقات الرسمية",
    approvedDomainsLabel: "نطاقات الشركاء المعتمدة",
    pageTitle: "عنوان الصفحة",
    pageDescription: "وصف الصفحة",
    registrar: "المسجّل",
    registrarAbuse: "بريد الإساءة لدى المسجّل",
    domainCreated: "تاريخ تسجيل النطاق",
    domainAge: "عمر النطاق",
    domainAgeDays: "{n} يوم",
    webRiskStatus: "Google Web Risk",
    webRiskFlagged: "مُشار إليه",
    webRiskClear: "غير مُشار إليه",
    finalUrl: "الرابط النهائي",
    httpStatus: "رمز HTTP",
    redirectChain: "إعادة التوجيه",
    searchQuery: "استعلام البحث",
    phone: "الهاتف",
    website: "الموقع",
    address: "العنوان",
    actionFailed: "فشل الإجراء.",
    signalLabels: {
      brand_in_domain: "اسم العلامة يظهر في النطاق",
      brand_in_url_path: "اسم العلامة يظهر في مسار الرابط",
      brand_in_subdomain: "اسم العلامة يظهر في النطاق الفرعي",
      homoglyph_domain: "النطاق يستخدم حروفاً متشابهة (homoglyph)",
      shared_hosting: "مستضاف على منصة استضافة مجانية/مشتركة",
      typo_domain: "النطاق يشبه علامتك (خطأ إملائي)",
      suspicious_keyword: "النطاق يحتوي كلمة مشبوهة (login/support/secure)",
      multiple_suspicious_keywords: "النطاق يحتوي عدة كلمات مشبوهة",
      high_risk_keyword: "النطاق يحتوي كلمة عالية الخطورة (login/payment/verify)",
      suspicious_tld: "النطاق يستخدم امتداداً كثير الإساءة",
      hyphenated_domain: "النطاق يستخدم صياغة العلامة بشرطة",
      brand_mentioned_on_page: "الصفحة تذكر علامتك",
      brand_in_title: "العلامة تظهر في عنوان الصفحة",
      login_form: "الصفحة تحتوي نموذج دخول أو حقل كلمة مرور",
      payment_form: "الصفحة تحتوي حقول دفع/بطاقة",
      otp_form: "الصفحة تطلب رمز تحقق (OTP)",
      official_claim: "الصفحة تدّعي أنها الموقع الرسمي",
      agent_claim: "الصفحة تدّعي أنها فرع/وكيل/موزع رسمي",
      official_phone_found: "الصفحة تعرض هاتفاً رسمياً",
      official_address_found: "الصفحة تعرض عنواناً رسمياً",
      favicon_matches_official: "أيقونة الموقع تطابق موقعك الرسمي",
      page_cloned_from_official: "نص الصفحة مشابه لموقعك الرسمي",
      newly_registered_domain: "النطاق مسجّل حديثاً (أقل من 90 يوماً)",
      parked_domain: "النطاق يبدو موقوفاً أو معروضاً للبيع",
      no_mx_record: "لا يوجد سجل بريد (MX) للنطاق",
      redirects_to_official: "الموقع يعيد التوجيه إلى نطاقك الرسمي",
      web_risk_flagged: "Google Web Risk يشير إلى أن الرابط خطر",
      unexpected_official_subdomain: "نطاق فرعي على نطاقك الرسمي وُجد في سجلات الشفافية",
    } as Record<string, string>,
    automatedChecks: "فحوصات آلية",
  },
} as const;

type Copy = (typeof COPY.en) | (typeof COPY.ar);

/** Brand-protection documentation, reused by Protection → Info. */
export const BRAND_PROTECTION_HOW = {
  en: {
    title: COPY.en.howTitle,
    steps: COPY.en.howSteps,
    footnote: COPY.en.howFootnote,
  },
  ar: {
    title: COPY.ar.howTitle,
    steps: COPY.ar.howSteps,
    footnote: COPY.ar.howFootnote,
  },
} as const;

function safeHttpUrl(raw: string | null | undefined): string | null {
  if (!raw) return null;
  try {
    const url = new URL(raw);
    return url.protocol === "https:" || url.protocol === "http:" ? url.toString() : null;
  } catch {
    return null;
  }
}

function formatWhen(value: string | null, never: string, locale: string): string {
  if (!value) return never;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return never;
  return date.toLocaleString(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US", {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

function ShieldIcon() {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      className="h-5 w-5"
      aria-hidden="true"
    >
      <path
        d="M12 3 5 6v5c0 4.5 2.9 8.4 7 10 4.1-1.6 7-5.5 7-10V6l-7-3Z"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path d="m9 12 2 2 4-4" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function isWebsiteAlert(alertType: string): boolean {
  return WEBSITE_ALERT_TYPES.includes(alertType);
}

interface AlertTypeCopy {
  fakeListing: string;
  duplicateListing: string;
  reviewAnomaly: string;
  mediaAlert: string;
  tampered: string;
  lookalike: string;
  impersonation: string;
  agentSite: string;
  unexpectedSubdomain: string;
}

function alertTypeLabel(alertType: string, copy: AlertTypeCopy): string {
  switch (alertType) {
    case "FAKE_LISTING":
      return copy.fakeListing;
    case "DUPLICATE_LISTING":
      return copy.duplicateListing;
    case "REVIEW_ANOMALY":
      return copy.reviewAnomaly;
    case "SUSPICIOUS_MEDIA":
      return copy.mediaAlert;
    case "DATA_TAMPERED":
      return copy.tampered;
    case "LOOKALIKE_DOMAIN":
      return copy.lookalike;
    case "WEBSITE_IMPERSONATION":
      return copy.impersonation;
    case "UNAUTHORIZED_AGENT_SITE":
      return copy.agentSite;
    case "UNEXPECTED_SUBDOMAIN":
      return copy.unexpectedSubdomain;
    default:
      return alertType;
  }
}

interface CasePayload {
  case_id: string | null;
  submission_channel: string | null;
  outcome: string | null;
  submitted: boolean;
}

function AlertCaseEditor({
  alert,
  copy,
  busy,
  onSave,
}: {
  alert: AlertRow;
  copy: Copy;
  busy: boolean;
  onSave: (payload: CasePayload) => void;
}) {
  const [open, setOpen] = useState(false);
  const [caseId, setCaseId] = useState(alert.case_id ?? "");
  const [channel, setChannel] = useState(alert.submission_channel ?? "");
  const [outcome, setOutcome] = useState(alert.outcome ?? "");
  const hasCase = Boolean(
    alert.case_id || alert.submitted_at || alert.submission_channel || alert.outcome,
  );
  const inputClass =
    "mt-1 h-8 w-full rounded-[8px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-2.5 text-[11.5px] text-[var(--ui-text)] outline-none focus-visible:border-deep-violet";
  return (
    <div className="mt-3 border-t border-[var(--ui-line)] pt-2.5">
      <div className="flex flex-wrap items-center gap-2 text-[10.5px]">
        {hasCase && (
          <>
            <span className="rounded-full bg-[var(--ui-sunken)] px-2 py-0.5 font-bold text-[var(--ui-ink-2)]">
              {copy.caseRecorded}
            </span>
            {alert.case_id && (
              <span className="font-sans text-[var(--ui-text)]">{alert.case_id}</span>
            )}
            {alert.submission_channel && (
              <span className="text-[var(--ui-ink-2)]">
                {copy.caseChannels[alert.submission_channel] ||
                  alert.submission_channel}
              </span>
            )}
            {alert.outcome && (
              <span className="text-[var(--ui-ink-2)]">
                {copy.caseOutcomes[alert.outcome] || alert.outcome}
              </span>
            )}
          </>
        )}
        <button
          type="button"
          onClick={() => setOpen((value) => !value)}
          className="ms-auto font-bold text-deep-violet hover:underline"
        >
          {open ? copy.caseCancel : hasCase ? copy.caseEdit : copy.caseAdd}
        </button>
      </div>
      {open && (
        <div className="mt-2 grid gap-2 sm:grid-cols-2">
          <label className="text-[10.5px] font-semibold text-[var(--ui-ink-2)]">
            {copy.caseIdLabel}
            <input
              value={caseId}
              onChange={(event) => setCaseId(event.target.value)}
              maxLength={120}
              className={inputClass}
            />
          </label>
          <label className="text-[10.5px] font-semibold text-[var(--ui-ink-2)]">
            {copy.caseChannelLabel}
            <select
              value={channel}
              onChange={(event) => setChannel(event.target.value)}
              className={inputClass}
            >
              <option value="">{copy.caseNone}</option>
              {Object.entries(copy.caseChannels).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label className="text-[10.5px] font-semibold text-[var(--ui-ink-2)]">
            {copy.caseOutcomeLabel}
            <select
              value={outcome}
              onChange={(event) => setOutcome(event.target.value)}
              className={inputClass}
            >
              <option value="">{copy.caseNone}</option>
              {Object.entries(copy.caseOutcomes).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <div className="flex items-end">
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                if (!caseId.trim() && !channel) {
                  setOpen(false);
                  return;
                }
                onSave({
                  case_id: caseId.trim() || null,
                  submission_channel: channel || null,
                  outcome: outcome || null,
                  submitted: Boolean(caseId.trim() || channel),
                });
                setOpen(false);
              }}
              className="inline-flex h-8 items-center justify-center rounded-[8px] bg-deep-violet px-3 text-[11.5px] font-bold text-white transition hover:bg-deep-violet/90 active:translate-y-px disabled:opacity-50"
            >
              {copy.caseSave}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

function SectionHeader({
  step,
  title,
  description,
  action,
}: {
  step?: string;
  title: string;
  description?: string;
  action?: ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-3">
      <div className="flex min-w-0 items-start gap-3">
        {step && (
          <span className="mt-0.5 inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-[8px] bg-deep-violet/10 text-[10.5px] font-bold tracking-[0.04em] text-deep-violet">
            {step}
          </span>
        )}
        <div className="min-w-0">
          <h3 className="text-[14.5px] font-bold tracking-tight text-[var(--ui-text)]">
            {title}
          </h3>
          {description && (
            <p className="mt-1 max-w-3xl text-[12px] leading-relaxed text-[var(--ui-ink-2)]">
              {description}
            </p>
          )}
        </div>
      </div>
      {action}
    </div>
  );
}

export default function GuardBrandProtection({
  showAlerts = true,
  showGuide = true,
}: {
  /** Protection → Scanning & monitoring keeps alerts in the Alerts & cases tab. */
  showAlerts?: boolean;
  /** Documentation lives in Protection → Info. */
  showGuide?: boolean;
} = {}) {
  const { locale } = useI18n();
  const c = locale === "ar" ? COPY.ar : COPY.en;
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [name, setName] = useState<string | null>(null);
  const [alertEmail, setAlertEmail] = useState<string | null>(null);
  const [domains, setDomains] = useState<string | null>(null);
  const [approvedDomains, setApprovedDomains] = useState<string | null>(null);
  const [websiteScanEnabled, setWebsiteScanEnabled] = useState<boolean | null>(null);
  const [regionCodes, setRegionCodes] = useState<string[] | null>(null);
  const [intervalHours, setIntervalHours] = useState<number | null>(null);
  const [scanEnabled, setScanEnabled] = useState<boolean | null>(null);
  const [keyword, setKeyword] = useState("");
  const [branchPlaceId, setBranchPlaceId] = useState("");
  const [branchName, setBranchName] = useState("");
  const [branchPhone, setBranchPhone] = useState("");
  const [branchWebsite, setBranchWebsite] = useState("");
  const [alertStatus, setAlertStatus] = useState<string>("OPEN");
  const [alertType, setAlertType] = useState<string>("");
  const [deleteConfirmId, setDeleteConfirmId] = useState<string | null>(null);
  const [selectedAlertIds, setSelectedAlertIds] = useState<Set<string>>(new Set());
  const [expandedChangeKeys, setExpandedChangeKeys] = useState<Set<string>>(new Set());
  const [configOpen, setConfigOpen] = useState(false);
  const [addBranchOpen, setAddBranchOpen] = useState(false);
  const [scansPageSize, setScansPageSize] = useState(10);
  const [scansPage, setScansPage] = useState(1);

  useEffect(() => {
    if (!configOpen && !addBranchOpen) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setConfigOpen(false);
        setAddBranchOpen(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [configOpen, addBranchOpen]);

  const brandQuery = useQuery({
    queryKey: ["guard", "brand"],
    staleTime: 30_000,
    queryFn: () => apiFetch("/api/v1/guard/brand") as Promise<BrandOverview>,
  });
  const alertsQuery = useQuery({
    queryKey: ["guard", "brand-alerts", alertStatus, alertType],
    enabled: showAlerts,
    staleTime: 30_000,
    queryFn: () => {
      const params = new URLSearchParams({ limit: "100" });
      if (alertStatus && alertStatus !== "ALL") params.set("status", alertStatus);
      if (alertType) params.set("alert_type", alertType);
      return apiFetch(`/api/v1/guard/alerts?${params.toString()}`) as Promise<AlertsResponse>;
    },
  });

  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(null), 6000);
    return () => window.clearTimeout(timer);
  }, [notice]);

  useEffect(() => {
    setSelectedAlertIds(new Set());
    setDeleteConfirmId(null);
  }, [alertStatus, alertType]);

  const overview = brandQuery.data;
  const brand = overview?.brand;
  const alerts = alertsQuery.data?.items ?? [];
  const summary = overview?.alerts_summary;
  const fallbackEnabled = brand?.free_fallback_enabled !== false;
  const websiteAvailable =
    brand?.website_scan_available !== false && brand?.website_scan_enabled !== false;
  const hasConnectedGoogleBranch = (overview?.whitelist ?? []).some(
    (row) => row.source === "google_channel" && Boolean(row.channel_id),
  );
  const mediaAvailable =
    brand?.media_scan_available === true && hasConnectedGoogleBranch;
  const canScan = Boolean(
    brand?.places_configured ||
      fallbackEnabled ||
      websiteAvailable ||
      mediaAvailable,
  );
  const selectableAlerts = alerts.filter(
    (alert) => alert.status !== "RESOLVED" && alert.status !== "IGNORED",
  );
  const selectedVisible = selectableAlerts.filter((alert) =>
    selectedAlertIds.has(alert.id),
  );
  const selectedCount = selectedVisible.length;
  const selectedOpenCount = selectedVisible.filter((alert) => alert.status === "OPEN").length;
  const selectedFakeCount = selectedVisible.filter(
    (alert) => alert.alert_type === "FAKE_LISTING",
  ).length;
  const selectedWebsiteCount = selectedVisible.filter((alert) =>
    isWebsiteAlert(alert.alert_type),
  ).length;
  const selectedWebsiteOnly = selectedWebsiteCount > 0 && selectedFakeCount === 0;
  const allSelected =
    selectableAlerts.length > 0 && selectedCount === selectableAlerts.length;

  const formName = name ?? brand?.name ?? "";
  const formEmail = alertEmail ?? brand?.alert_email ?? "";
  const formDomains = domains ?? (brand?.official_domains ?? []).join(", ");
  const formApprovedDomains =
    approvedDomains ?? (brand?.approved_domains ?? []).join(", ");
  const formWebsiteScan = websiteScanEnabled ?? brand?.website_scan_enabled ?? true;
  const formRegionCodes = regionCodes ?? brand?.region_codes ?? [];
  const formInterval = intervalHours ?? brand?.scan_interval_hours ?? 12;
  const formScanEnabled = scanEnabled ?? brand?.scan_enabled ?? true;
  const detectedDomains = useMemo(() => {
    const out = new Set<string>();
    for (const row of overview?.whitelist ?? []) {
      const raw = row.official_website || "";
      try {
        const host = new URL(raw).hostname.toLowerCase().replace(/^www\./, "");
        if (host && host.includes(".")) out.add(host);
      } catch {
        // ignore non-URL values
      }
    }
    return [...out];
  }, [overview?.whitelist]);
  const setupDone = {
    name: formName.trim().length > 0,
    branches: (overview?.whitelist?.length ?? 0) > 0,
    domains: formDomains.trim().length > 0,
    email: formEmail.trim().length > 0,
    scan: Boolean(brand?.last_scan_at),
  };
  const setupCount = Object.values(setupDone).filter(Boolean).length;
  const countryOptions = useMemo(
    () =>
      GUARD_COUNTRY_CODES.map((code) => ({
        code,
        label: guardCountryLabel(code, locale),
      })).sort((a, b) =>
        a.label.localeCompare(b.label, locale === "ar" ? "ar" : "en"),
      ),
    [locale],
  );

  const invalidate = async () => {
    await queryClient.invalidateQueries({ queryKey: ["guard"] });
  };

  const run = async (
    key: string,
    action: () => Promise<void>,
    success?: string,
  ): Promise<boolean> => {
    setBusy(key);
    setError(null);
    setNotice(null);
    try {
      await action();
      if (success) setNotice(success);
      await invalidate();
      return true;
    } catch (e) {
      setError(e instanceof Error ? e.message : c.actionFailed);
      return false;
    } finally {
      setBusy(null);
    }
  };

  const saveSettings = () =>
    run(
      "brand-save",
      async () => {
        await apiFetch("/api/v1/guard/brand", {
          method: "PUT",
          body: JSON.stringify({
            name: formName.trim(),
            alert_email: formEmail.trim(),
            official_domains: formDomains
              .split(",")
              .map((value) => value.trim())
              .filter(Boolean),
            approved_domains: formApprovedDomains
              .split(",")
              .map((value) => value.trim())
              .filter(Boolean),
            website_scan_enabled: formWebsiteScan,
            region_codes: formRegionCodes,
            scan_interval_hours: Number(formInterval),
            scan_enabled: formScanEnabled,
          }),
        });
        setName(null);
        setAlertEmail(null);
        setDomains(null);
        setApprovedDomains(null);
        setWebsiteScanEnabled(null);
        setRegionCodes(null);
        setIntervalHours(null);
        setScanEnabled(null);
      },
      c.saved,
    );

  const scanNow = () =>
    run("brand-scan", async () => {
      const out = (await apiFetch("/api/v1/guard/brand/scan-now", {
        method: "POST",
      })) as {
        configured?: boolean;
        queries?: number;
        candidates?: number;
        alerts_created?: number;
        reason?: string | null;
      };
      if (!out.configured) {
        throw new Error(out.reason || c.scanNotConfigured);
      }
      setNotice(
        c.scanQueued
          .replace("{q}", String(out.queries ?? 0))
          .replace("{c}", String(out.candidates ?? 0))
          .replace("{a}", String(out.alerts_created ?? 0)),
      );
    });

  const addKeyword = () =>
    run(
      "keyword-add",
      async () => {
        const value = keyword.trim();
        if (!value) return;
        await apiFetch("/api/v1/guard/brand/keywords", {
          method: "POST",
          body: JSON.stringify({ keyword: value }),
        });
        setKeyword("");
      },
      c.keywordAdded,
    );

  const removeKeyword = (id: string) =>
    run(
      `keyword-${id}`,
      async () => {
        await apiFetch(`/api/v1/guard/brand/keywords/${encodeURIComponent(id)}`, {
          method: "DELETE",
        });
      },
      c.keywordRemoved,
    );

  const addBranch = async (): Promise<boolean> => {
    if (!branchPlaceId.trim()) return false;
    return run(
      "branch-add",
      async () => {
        await apiFetch("/api/v1/guard/brand/whitelist", {
          method: "POST",
          body: JSON.stringify({
            place_id: branchPlaceId.trim(),
            official_name: branchName.trim() || null,
            official_phone: branchPhone.trim() || null,
            official_website: branchWebsite.trim() || null,
          }),
        });
        setBranchPlaceId("");
        setBranchName("");
        setBranchPhone("");
        setBranchWebsite("");
      },
      c.branchAdded,
    );
  };

  const removeBranch = (id: string) =>
    run(
      `branch-${id}`,
      async () => {
        await apiFetch(`/api/v1/guard/brand/whitelist/${encodeURIComponent(id)}`, {
          method: "DELETE",
        });
      },
      c.branchRemoved,
    );

  const validateBranches = () =>
    run("branch-validate", async () => {
      const out = (await apiFetch("/api/v1/guard/brand/whitelist/validate", {
        method: "POST",
      })) as { checked?: number; counts?: Record<string, number> };
      const counts = out.counts || {};
      setNotice(
        c.branchesValidated
          .replace("{n}", String(out.checked ?? 0))
          .replace("{valid}", String(counts.valid ?? 0))
          .replace("{notFound}", String(counts.not_found ?? 0))
          .replace("{moved}", String(counts.moved ?? 0)),
      );
    });

  const setAlert = (id: string, status: "REPORTED" | "RESOLVED" | "IGNORED") =>
    run(`alert-${id}-${status}`, async () => {
      await apiFetch(`/api/v1/guard/alerts/${encodeURIComponent(id)}/status`, {
        method: "POST",
        body: JSON.stringify({ status }),
      });
    });

  const deleteMedia = (id: string) =>
    run(
      `alert-${id}-delete-media`,
      async () => {
        await apiFetch(
          `/api/v1/guard/alerts/${encodeURIComponent(id)}/media/delete`,
          { method: "POST" },
        );
        setDeleteConfirmId(null);
      },
      c.mediaDeleted,
    );

  const saveCase = (id: string, payload: CasePayload) =>
    run(
      `alert-case-${id}`,
      async () => {
        await apiFetch(`/api/v1/guard/alerts/${encodeURIComponent(id)}/case`, {
          method: "POST",
          body: JSON.stringify(payload),
        });
      },
      c.caseSaved,
    );

  const whitelistAlert = (id: string) =>
    run(`alert-${id}-white`, async () => {
      await apiFetch(`/api/v1/guard/alerts/${encodeURIComponent(id)}/whitelist`, {
        method: "POST",
      });
    });

  const toggleAlertSelection = (id: string) =>
    setSelectedAlertIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const toggleSelectAll = () =>
    setSelectedAlertIds(
      allSelected ? new Set() : new Set(selectableAlerts.map((alert) => alert.id)),
    );

  const bulkUpdateStatus = (status: "REPORTED" | "RESOLVED") =>
    run(
      `bulk-${status.toLowerCase()}`,
      async () => {
        const ids = selectedVisible.map((alert) => alert.id);
        if (!ids.length) return;
        const out = (await apiFetch("/api/v1/guard/alerts/bulk-status", {
          method: "POST",
          body: JSON.stringify({ alert_ids: ids, status }),
        })) as { updated?: number; skipped?: number };
        setSelectedAlertIds(new Set());
        const base = (status === "REPORTED" ? c.bulkReported : c.bulkResolved).replace(
          "{n}",
          String(out.updated ?? 0),
        );
        const skipped = out.skipped ?? 0;
        setNotice(
          skipped > 0
            ? `${base} ${c.bulkPartial.replace("{m}", String(skipped))}`
            : base,
        );
      },
    );

  const bulkWhitelist = () =>
    run("bulk-whitelist", async () => {
      const ids = selectedVisible.map((alert) => alert.id);
      if (!ids.length) return;
      const out = (await apiFetch("/api/v1/guard/alerts/bulk-whitelist", {
        method: "POST",
        body: JSON.stringify({ alert_ids: ids }),
      })) as { updated?: number; skipped?: number };
      setSelectedAlertIds(new Set());
      const template = selectedWebsiteOnly
        ? c.bulkWhitelistedWebsites
        : c.bulkWhitelisted;
      const base = template.replace("{n}", String(out.updated ?? 0));
      const skipped = out.skipped ?? 0;
      setNotice(
        skipped > 0
          ? `${base} ${c.bulkPartial.replace("{m}", String(skipped))}`
          : base,
      );
    });

  const statusLabel = (value: string): string => {
    switch (value.toUpperCase()) {
      case "OPEN":
        return c.open;
      case "REPORTED":
        return c.reported;
      case "RESOLVED":
        return c.resolved;
      case "IGNORED":
        return c.ignored;
      default:
        return value;
    }
  };

  const severityLabel = (value: string): string => {
    const key = value.toLowerCase();
    if (key === "high") return c.severityHigh;
    if (key === "low") return c.severityLow;
    return c.severityMedium;
  };

  const sourceLabel = (value: string): string =>
    value === "manual"
      ? c.sourceManual
      : value === "mcp"
        ? c.sourceMcp
        : c.sourceScheduled;

  const sourceCheckLabel = (value: string | undefined): string =>
    value === "manual"
      ? c.sourceManualCheck
      : value === "mcp"
        ? c.sourceMcpCheck
        : c.sourceScheduledCheck;

  const originLabel = (value: string | undefined): string => {
    switch (value) {
      case "merchant_edit":
        return c.originMerchantEdit;
      case "consumer_view":
        return c.originConsumerView;
      case "pending_edit":
        return c.originPendingEdit;
      case "diff_mask":
        return c.originDiffMask;
      case "listing_changed":
        return c.originListingChanged;
      default:
        return c.originUnknown;
    }
  };

  const scanErrorLabel = (raw: string | null | undefined): string => {
    if (!raw) return "";
    const kind = classifyScanError(raw);
    if (kind === "db_closed") return c.scanErrDbClosed;
    if (kind === "timeout") return c.scanErrTimeout;
    return summarizeScanError(raw) || c.scanFailed;
  };

  const toggleExpandedChange = (key: string) => {
    setExpandedChangeKeys((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  };

  const guardValueLabels = { allDay: c.hoursAllDay, closed: c.hoursClosed };

  const copyDomain = async (domain: string) => {
    try {
      await navigator.clipboard.writeText(domain);
      setError(null);
      setNotice(c.domainCopied);
    } catch {
      setError(c.actionFailed);
    }
  };

  if (brandQuery.isPending) {
    return (
      <section
        id="brand-protection"
        className={CARD_CLASS}
      >
        <p className="text-[12px] text-[var(--ui-ink-2)]">{c.loading}</p>
      </section>
    );
  }
  if (brandQuery.isError || !brand) {
    return (
      <section
        id="brand-protection"
        className="rounded-[8px] border border-red-200 bg-red-50 p-4 text-[12px] text-red-700"
      >
        {c.loadFailed}{" "}
        <button type="button" onClick={() => void brandQuery.refetch()} className="font-bold underline">
          {c.retry}
        </button>
      </section>
    );
  }

  const keywordRows = overview?.keywords ?? [];
  const whitelistRows = overview?.whitelist ?? [];
  const scans = overview?.scans ?? [];
  const scansTotalPages = Math.max(1, Math.ceil(scans.length / scansPageSize));
  const safeScansPage = Math.min(Math.max(1, scansPage), scansTotalPages);
  const scansStart = (safeScansPage - 1) * scansPageSize;
  const pagedScans = scans.slice(scansStart, scansStart + scansPageSize);
  const filteredAlerts = (alertStatus && alertStatus !== "OPEN") || Boolean(alertType);
  const branchCountLabel =
    whitelistRows.length === 1
      ? c.branchesCountOne
      : c.branchesCountMany.replace("{n}", String(whitelistRows.length));

  return (
    <section id="brand-protection" aria-label={c.title} className="space-y-4">
      {/* Hero summary */}
      <div className={CARD_CLASS}>
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="flex min-w-0 items-start gap-3.5">
            <span className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-[8px] bg-deep-violet text-white">
              <ShieldIcon />
            </span>
            <div className="min-w-0">
              <p className="text-[10px] font-bold uppercase tracking-[0.16em] text-[var(--ui-ink-2)]">
                {c.eyebrow}
              </p>
              <h2 className="mt-0.5 text-[16px] font-bold tracking-tight text-[var(--ui-text)] sm:text-[18px]">
                {c.title}
              </h2>
              <p className="mt-1 max-w-3xl text-[12.5px] leading-relaxed text-[var(--ui-ink-2)]">
                {c.sub}
              </p>
            </div>
          </div>
          <div className="grid w-full grid-cols-3 gap-2.5 sm:w-auto">
            <div className="min-w-[112px] rounded-[8px] border border-red-200 bg-red-50 px-3.5 py-2.5">
              <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-red-700/85">
                {c.openFake}
              </p>
              <p className="mt-1 font-display text-[22px] font-bold leading-none text-[var(--ui-text)]">
                {summary?.open_fake ?? 0}
              </p>
            </div>
            <div className="min-w-[112px] rounded-[8px] border border-amber-200 bg-amber-50 px-3.5 py-2.5">
              <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-amber-800/85">
                {c.openTampered}
              </p>
              <p className="mt-1 font-display text-[22px] font-bold leading-none text-[var(--ui-text)]">
                {summary?.open_tampered ?? 0}
              </p>
            </div>
            <div className="min-w-[112px] rounded-[8px] border border-orange-200 bg-orange-50 px-3.5 py-2.5">
              <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-orange-800/85">
                {c.openWebsiteRisks}
              </p>
              <p className="mt-1 font-display text-[22px] font-bold leading-none text-[var(--ui-text)]">
                {summary?.open_website ?? 0}
              </p>
            </div>
          </div>
        </div>
      </div>

      {!brand.places_configured && (
        <p className="rounded-[8px] border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-[12px] leading-relaxed text-amber-900">
          {fallbackEnabled ? c.placesOffFallback : c.placesOff}
        </p>
      )}
      {notice && (
        <p
          role="status"
          className="rounded-[8px] border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-[12px] font-semibold text-emerald-700"
        >
          {notice}
        </p>
      )}
      {error && (
        <p
          role="alert"
          className="rounded-[8px] border border-red-200 bg-red-50 px-3.5 py-2.5 text-[12px] font-semibold text-red-700"
        >
          {error}
        </p>
      )}

      {/* 02. Brand configuration summary */}
      <div className={CARD_CLASS}>
        <SectionHeader
          title={c.configTitle}
          description={c.configHint}
          action={
            <button
              type="button"
              onClick={() => setConfigOpen(true)}
              aria-haspopup="dialog"
              className={PRIMARY_BUTTON}
            >
              {c.openConfig}
            </button>
          }
        />
        <dl className="mt-4 grid gap-3 text-[11.5px] sm:grid-cols-2 lg:grid-cols-4">
          <div className="min-w-0">
            <dt className="font-bold text-[var(--ui-ink-2)]">{c.brandName}</dt>
            <dd className="mt-0.5 break-words text-[12.5px] font-semibold text-[var(--ui-text)]">
              {brand.name || c.notSet}
            </dd>
          </div>
          <div className="min-w-0">
            <dt className="font-bold text-[var(--ui-ink-2)]">{c.alertEmail}</dt>
            <dd className="mt-0.5 break-words text-[12.5px] font-semibold text-[var(--ui-text)]">
              {brand.alert_email || c.notSet}
            </dd>
          </div>
          <div className="min-w-0">
            <dt className="font-bold text-[var(--ui-ink-2)]">{c.domains}</dt>
            <dd className="mt-0.5 break-words text-[12.5px] font-semibold text-[var(--ui-text)]">
              {(brand.official_domains || []).length
                ? brand.official_domains.join(", ")
                : c.noDomains}
            </dd>
          </div>
          <div className="min-w-0">
            <dt className="font-bold text-[var(--ui-ink-2)]">{c.interval}</dt>
            <dd className="mt-0.5 text-[12.5px] font-semibold text-[var(--ui-text)]">
              {c.hours.replace("{n}", String(brand.scan_interval_hours))}
            </dd>
          </div>
        </dl>
      </div>

      {/* 01. Official branches */}
      <div className={CARD_CLASS}>
        <SectionHeader
          step="01"
          title={c.branchesTitle}
          description={c.branchesHint}
          action={
            <div className="flex shrink-0 items-center gap-1.5">
              <button
                type="button"
                onClick={() => void validateBranches()}
                disabled={busy !== null || whitelistRows.length === 0}
                className={SECONDARY_BUTTON}
              >
                {busy === "branch-validate"
                  ? c.validatingBranches
                  : c.validateBranches}
              </button>
              <span className="ui-chip shrink-0 px-2.5 py-1 text-[10.5px] font-bold text-[var(--ui-ink-2)]">
                {branchCountLabel}
              </span>
            </div>
          }
        />

        {whitelistRows.length === 0 ? (
          <p className="mt-4 rounded-[8px] border border-dashed border-[var(--ui-line-strong)] bg-[var(--ui-sunken)]/25 p-5 text-center text-[12px] text-[var(--ui-ink-2)]">
            {c.branchesEmpty}
          </p>
        ) : (
          <ul className="mt-4 grid gap-2.5 md:grid-cols-2">
            {whitelistRows.map((row) => {
              const displayName = row.official_name || row.place_id;
              const initial = displayName.trim().charAt(0).toUpperCase() || "B";
              return (
                <li key={row.id} className={INNER_CARD_CLASS}>
                  <div className="flex items-start justify-between gap-2">
                    <div className="flex min-w-0 items-start gap-2.5">
                      <span className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-[8px] bg-deep-violet/10 text-[12px] font-bold text-deep-violet">
                        {initial}
                      </span>
                      <div className="min-w-0">
                        <p className="truncate text-[12.5px] font-bold text-[var(--ui-text)]">
                          {displayName}
                        </p>
                        <span
                          className={`mt-1 inline-flex rounded-full px-2 py-0.5 text-[10px] font-bold ${
                            row.source === "google_channel"
                              ? "bg-emerald-500/10 text-emerald-700"
                              : "bg-[var(--ui-sunken)] text-[var(--ui-ink-2)]"
                          }`}
                        >
                          {row.source === "google_channel" ? c.connected : c.manual}
                        </span>
                        {row.validation_status &&
                          row.validation_status !== "unchecked" && (
                            <span
                              className={`mt-1 ms-1 inline-flex rounded-full px-2 py-0.5 text-[10px] font-bold ${
                                row.validation_status === "valid"
                                  ? "bg-emerald-500/10 text-emerald-700"
                                  : row.validation_status === "not_found"
                                    ? "bg-red-100 text-red-700"
                                    : "bg-amber-100 text-amber-900"
                              }`}
                            >
                              {row.validation_status === "valid"
                                ? c.branchStatusValid
                                : row.validation_status === "moved"
                                  ? c.branchStatusMoved
                                  : c.branchStatusNotFound}
                            </span>
                          )}
                      </div>
                    </div>
                    <div className="flex shrink-0 flex-wrap items-center justify-end gap-1">
                      {row.channel_id && (
                        <Link
                          href={`/dashboard/guard/locations/${encodeURIComponent(row.channel_id)}`}
                          aria-label={c.openBranchPageAria.replace("{name}", displayName)}
                          className="rounded-[8px] border border-deep-violet/30 bg-deep-violet/5 px-2 py-1 text-[10.5px] font-bold text-deep-violet transition hover:bg-deep-violet/10"
                        >
                          {c.openBranchPage} →
                        </Link>
                      )}
                      {row.removable && (
                        <button
                          type="button"
                          aria-label={c.removeBranchAria.replace("{name}", displayName)}
                          onClick={() => void removeBranch(row.id)}
                          disabled={busy !== null}
                          className="rounded-[8px] px-2 py-1 text-[10.5px] font-bold text-red-600 transition hover:bg-red-50 disabled:opacity-50"
                        >
                          {c.remove}
                        </button>
                      )}
                    </div>
                  </div>
                  <dl className="mt-3 space-y-1.5 border-t border-[var(--ui-line)] pt-2.5 text-[11px]">
                    <div className="flex gap-2">
                      <dt className="w-[72px] shrink-0 font-semibold text-[var(--ui-ink-2)]">
                        {c.placeIdShort}
                      </dt>
                      <dd className="min-w-0 break-all font-sans text-[10.5px] text-[var(--ui-text)]">
                        {row.place_id}
                      </dd>
                    </div>
                    {row.official_phone && (
                      <div className="flex gap-2">
                        <dt className="w-[72px] shrink-0 font-semibold text-[var(--ui-ink-2)]">
                          {c.phone}
                        </dt>
                        <dd className="min-w-0 break-words text-[var(--ui-text)]">
                          {row.official_phone}
                        </dd>
                      </div>
                    )}
                    {row.official_website && (
                      <div className="flex gap-2">
                        <dt className="w-[72px] shrink-0 font-semibold text-[var(--ui-ink-2)]">
                          {c.website}
                        </dt>
                        <dd className="min-w-0 break-all text-[var(--ui-text)]">
                          {row.official_website}
                        </dd>
                      </div>
                    )}
                    {row.address && (
                      <div className="flex gap-2">
                        <dt className="w-[72px] shrink-0 font-semibold text-[var(--ui-ink-2)]">
                          {c.address}
                        </dt>
                        <dd className="min-w-0 break-words text-[var(--ui-ink-2)]">
                          {row.address}
                        </dd>
                      </div>
                    )}
                  </dl>
                </li>
              );
            })}
          </ul>
        )}

        <div className="mt-4">
          <button
            type="button"
            onClick={() => setAddBranchOpen(true)}
            aria-haspopup="dialog"
            className={SECONDARY_BUTTON}
          >
            + {c.openAddBranch}
          </button>
        </div>
      </div>

      {/* 02. Brand configuration dialog */}
      {configOpen && (
        <div
          className="fixed inset-0 z-[100] flex items-center justify-center bg-ink/50 p-4"
          role="presentation"
          onClick={() => setConfigOpen(false)}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="brand-config-title"
            onClick={(event) => event.stopPropagation()}
            className="flex max-h-[90vh] w-full max-w-5xl flex-col overflow-hidden rounded-[12px] border border-[var(--ui-line)] bg-[var(--ui-surface)] shadow-2xl"
          >
            <div className="flex shrink-0 items-start justify-between gap-3 border-b border-[var(--ui-line)] px-4 py-3 sm:px-5">
              <div className="min-w-0">
                <h3 id="brand-config-title" className="text-[15px] font-bold text-[var(--ui-text)]">
                  {c.configTitle}
                </h3>
                <p className="mt-0.5 text-[11.5px] leading-relaxed text-[var(--ui-ink-2)]">
                  {c.configHint}
                </p>
              </div>
              <button type="button" onClick={() => setConfigOpen(false)} className={SECONDARY_BUTTON}>
                {c.closeDialog}
              </button>
            </div>
            <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4 sm:p-5">
              {notice && (
                <p role="status" className="rounded-[8px] border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-[12px] font-semibold text-emerald-700">
                  {notice}
                </p>
              )}
              {error && (
                <p role="alert" className="rounded-[8px] border border-red-200 bg-red-50 px-3.5 py-2.5 text-[12px] font-semibold text-red-700">
                  {error}
                </p>
              )}
        {setupCount < 5 && (
          <div className="mt-4 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-3.5">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <h4 className="text-[12.5px] font-bold text-[var(--ui-text)]">
                  {c.setupTitle}
                </h4>
                <p className="mt-0.5 text-[11px] text-[var(--ui-ink-2)]">
                  {c.setupHint}
                </p>
              </div>
              <span className="ui-chip px-2.5 py-1 text-[10.5px] font-bold text-[var(--ui-ink-2)]">
                {setupCount}/5
              </span>
            </div>
            <ul className="mt-3 grid gap-1.5 sm:grid-cols-2">
              {(
                [
                  [setupDone.name, c.setupName],
                  [setupDone.branches, c.setupBranches],
                  [setupDone.domains, c.setupDomains],
                  [setupDone.email, c.setupEmail],
                  [setupDone.scan, c.setupScan],
                ] as const
              ).map(([done, label]) => (
                <li key={label} className="flex items-center gap-2 text-[11.5px]">
                  <span
                    className={`inline-flex h-4 w-4 shrink-0 items-center justify-center rounded-full text-[10px] font-bold ${
                      done
                        ? "bg-emerald-100 text-emerald-700"
                        : "border border-[var(--ui-line)] bg-[var(--ui-surface)] text-[var(--ui-ink-2)]"
                    }`}
                    aria-hidden="true"
                  >
                    {done ? "✓" : ""}
                  </span>
                  <span className={done ? "text-[var(--ui-ink-2)]" : "text-[var(--ui-text)]"}>
                    {label}
                  </span>
                </li>
              ))}
            </ul>
            {detectedDomains.length > 0 && !setupDone.domains && (
              <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-[var(--ui-line)] pt-3">
                <p className="text-[10.5px] text-[var(--ui-ink-2)]">
                  {c.setupDetectedDomains}:{" "}
                  <span className="font-semibold text-[var(--ui-text)]">
                    {detectedDomains.join(", ")}
                  </span>
                </p>
                <button
                  type="button"
                  onClick={() => setDomains(detectedDomains.join(", "))}
                  className={SECONDARY_BUTTON}
                >
                  {c.setupUseDetected}
                </button>
              </div>
            )}
          </div>
        )}
        <div className="mt-4 grid gap-3 lg:grid-cols-5">
          <div className={`${INNER_CARD_CLASS} lg:col-span-3`}>
            <h4 className="text-[12.5px] font-bold text-[var(--ui-text)]">{c.settingsTitle}</h4>
            <div className="mt-3 grid gap-3 sm:grid-cols-2">
              <label className={FIELD_LABEL}>
                {c.brandName}
                <input
                  value={formName}
                  onChange={(e) => setName(e.target.value)}
                  className="input-field mt-1 w-full"
                  maxLength={160}
                />
              </label>
              <label className={FIELD_LABEL}>
                {c.alertEmail}
                <input
                  type="email"
                  value={formEmail}
                  onChange={(e) => setAlertEmail(e.target.value)}
                  className="input-field mt-1 w-full"
                  maxLength={254}
                />
                <span className={FIELD_HINT}>{c.alertEmailHint}</span>
              </label>
              <label className={`${FIELD_LABEL} sm:col-span-2`}>
                {c.domains}
                <input
                  value={formDomains}
                  onChange={(e) => setDomains(e.target.value)}
                  className="input-field mt-1 w-full"
                  placeholder="example.com, www.example.com"
                />
                <span className={FIELD_HINT}>{c.domainsHint}</span>
              </label>
              <label className={`${FIELD_LABEL} sm:col-span-2`}>
                {c.approvedDomains}
                <input
                  value={formApprovedDomains}
                  onChange={(e) => setApprovedDomains(e.target.value)}
                  className="input-field mt-1 w-full"
                  placeholder="partner.example, agency.example"
                />
                <span className={FIELD_HINT}>{c.approvedDomainsHint}</span>
              </label>
              <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3 sm:col-span-2">
                <label className="inline-flex items-center gap-2 text-[12px] font-semibold text-[var(--ui-text)]">
                  <input
                    type="checkbox"
                    checked={formWebsiteScan}
                    onChange={(e) => setWebsiteScanEnabled(e.target.checked)}
                    disabled={brand.website_scan_available === false}
                    className="h-4 w-4 accent-[#3d1d6e] disabled:opacity-40"
                  />
                  {c.websiteProtection}
                </label>
                <p className="mt-1 text-[10.5px] leading-relaxed text-[var(--ui-ink-2)]">
                  {brand.website_scan_available === false
                    ? c.websiteOff
                    : c.websiteProtectionHint}
                </p>
              </div>
              <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3 sm:col-span-2">
                <p className="text-[11.5px] font-bold text-[var(--ui-text)]">
                  {c.searchCountries}
                </p>
                <p className="mt-1 text-[10.5px] leading-relaxed text-[var(--ui-ink-2)]">
                  {c.searchCountriesHint}
                </p>
                <div className="mt-2 flex flex-wrap items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => setRegionCodes([])}
                    aria-pressed={formRegionCodes.length === 0}
                    className={`rounded-full border px-2.5 py-1 text-[11px] font-bold transition ${
                      formRegionCodes.length === 0
                        ? "border-deep-violet bg-deep-violet text-white"
                        : "border-[var(--ui-line)] bg-[var(--ui-surface)] text-[var(--ui-ink-2)] hover:bg-[var(--ui-sunken)]"
                    }`}
                  >
                    {c.worldwide}
                  </button>
                  {formRegionCodes.map((code) => (
                    <span
                      key={code}
                      className="inline-flex items-center gap-1.5 rounded-full border border-deep-violet/15 bg-deep-violet/[0.06] px-2.5 py-1 text-[11px] font-semibold text-deep-violet"
                    >
                      {guardCountryLabel(code, locale)}
                      <button
                        type="button"
                        aria-label={c.removeCountryAria.replace(
                          "{name}",
                          guardCountryLabel(code, locale),
                        )}
                        onClick={() =>
                          setRegionCodes(formRegionCodes.filter((item) => item !== code))
                        }
                        className="text-deep-violet/75 transition hover:text-red-600"
                      >
                        ×
                      </button>
                    </span>
                  ))}
                </div>
                <div className="mt-2 flex flex-wrap items-center gap-2">
                  <select
                    value=""
                    aria-label={c.addCountryAria}
                    onChange={(e) => {
                      const code = e.target.value;
                      e.target.value = "";
                      if (!code || formRegionCodes.includes(code)) return;
                      setRegionCodes([...formRegionCodes, code]);
                    }}
                    className="input-field w-auto max-w-full py-1.5"
                  >
                    <option value="">{c.addCountry}</option>
                    {countryOptions
                      .filter((option) => !formRegionCodes.includes(option.code))
                      .map((option) => (
                        <option key={option.code} value={option.code}>
                          {option.label}
                        </option>
                      ))}
                  </select>
                  <span className="text-[10.5px] text-[var(--ui-ink-2)]">
                    {c.scanEstimate
                      .replace(
                        "{queries}",
                        String(
                          Math.min(
                            40,
                            Math.max(1, 1 + keywordRows.length) *
                              Math.max(1, formRegionCodes.length),
                          ),
                        ),
                      )
                      .replace("{keywords}", String(Math.max(1, 1 + keywordRows.length)))
                      .replace(
                        "{countries}",
                        String(Math.max(1, formRegionCodes.length)),
                      )}
                  </span>
                </div>
              </div>
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 py-2.5 sm:col-span-2">
                <label className="inline-flex items-center gap-2 text-[12px] font-semibold text-[var(--ui-text)]">
                  <input
                    type="checkbox"
                    checked={formScanEnabled}
                    onChange={(e) => setScanEnabled(e.target.checked)}
                    className="h-4 w-4 accent-[#3d1d6e]"
                  />
                  {c.scanEnabled}
                </label>
                <label className="inline-flex items-center gap-2 text-[11.5px] font-semibold text-[var(--ui-ink-2)]">
                  {c.interval}
                  <select
                    value={formInterval}
                    onChange={(e) => setIntervalHours(Number(e.target.value))}
                    className="input-field w-auto py-1.5"
                  >
                    {[6, 12, 24, 48].map((hours) => (
                      <option key={hours} value={hours}>
                        {c.hours.replace("{n}", String(hours))}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <div className="sm:col-span-2">
                <button
                  type="button"
                  onClick={async () => {
                    if (await saveSettings()) setConfigOpen(false);
                  }}
                  disabled={busy !== null}
                  className={PRIMARY_BUTTON}
                >
                  {busy === "brand-save" ? c.saving : c.save}
                </button>
              </div>
            </div>
          </div>

          <div className={`${INNER_CARD_CLASS} flex flex-col lg:col-span-2`}>
            <h4 className="text-[12.5px] font-bold text-[var(--ui-text)]">{c.keywordsTitle}</h4>
            <p className="mt-1 text-[11.5px] leading-relaxed text-[var(--ui-ink-2)]">
              {c.keywordsHint}
            </p>
            <div className="mt-3 flex flex-wrap gap-1.5">
              <span className="inline-flex items-center gap-1.5 rounded-full border border-deep-violet/15 bg-deep-violet/[0.06] px-2.5 py-1 text-[11px] font-semibold text-deep-violet">
                {brand.name}
                <span className="rounded-full bg-[var(--ui-surface)] px-1.5 py-0.5 text-[9.5px] font-bold uppercase tracking-[0.04em] text-[var(--ui-ink-2)]">
                  {c.alwaysSearched}
                </span>
              </span>
              {keywordRows.map((row) => (
                <span
                  key={row.id}
                  className="inline-flex items-center gap-1.5 rounded-full border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2.5 py-1 text-[11px] font-semibold text-[var(--ui-text)]"
                >
                  {row.keyword}
                  <button
                    type="button"
                    aria-label={`${c.remove} ${row.keyword}`}
                    onClick={() => void removeKeyword(row.id)}
                    disabled={busy !== null}
                    className="text-ink/65 transition hover:text-red-600 disabled:opacity-40"
                  >
                    ×
                  </button>
                </span>
              ))}
            </div>
            {keywordRows.length === 0 && (
              <p className="mt-2 text-[10.5px] text-[var(--ui-ink-2)]">
                {c.keywordsEmpty}
              </p>
            )}
            <div className="mt-4 flex gap-2">
              <input
                value={keyword}
                aria-label={c.keywordInputAria}
                onChange={(e) => setKeyword(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    void addKeyword();
                  }
                }}
                placeholder={c.keywordPh}
                maxLength={160}
                className="input-field min-w-0 flex-1"
              />
              <button
                type="button"
                onClick={() => void addKeyword()}
                disabled={busy !== null || !keyword.trim()}
                className={SECONDARY_BUTTON}
              >
                {c.addKeyword}
              </button>
            </div>
          </div>
        </div>
            </div>
          </div>
        </div>
      )}
      {/* 03. Scans & results */}
      <div className={CARD_CLASS}>
        <SectionHeader
          step="02"
          title={c.scansTitle}
          description={c.scansHint}
          action={
            <button
              type="button"
              onClick={() => void scanNow()}
              disabled={busy !== null || !canScan}
              className={PRIMARY_BUTTON}
            >
              {busy === "brand-scan" ? c.scanning : c.scanNow}
            </button>
          }
        />

        {!canScan ? (
          <p className="mt-3 text-[11.5px] text-[var(--ui-ink-2)]">
            {c.scheduleUnavailable}
          </p>
        ) : (
          <div className="mt-4 grid gap-2.5 sm:grid-cols-3">
            <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/35 px-3.5 py-2.5">
              <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                {c.lastScan}
              </p>
              <p className="mt-1 text-[12px] font-semibold text-[var(--ui-text)]">
                {formatWhen(brand.last_scan_at, c.notScannedYet, locale)}
              </p>
            </div>
            {brand.scan_enabled && brand.next_scan_at && (
              <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/35 px-3.5 py-2.5">
                <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                  {c.nextScan}
                </p>
                <p className="mt-1 text-[12px] font-semibold text-[var(--ui-text)]">
                  {formatWhen(brand.next_scan_at, c.never, locale)}
                </p>
              </div>
            )}
            <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/35 px-3.5 py-2.5">
              <p className="text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                {c.scanEvery}
              </p>
              <p className="mt-1 text-[12px] font-semibold text-[var(--ui-text)]">
                {brand.scan_enabled
                  ? c.hours.replace("{n}", String(brand.scan_interval_hours))
                  : c.scheduleOffValue}
              </p>
            </div>
          </div>
        )}
        {canScan && !brand.places_configured && fallbackEnabled && (
          <p className="mt-2 text-[11.5px] text-[var(--ui-ink-2)]">{c.fallbackActive}</p>
        )}
        {canScan && !brand.scan_enabled && (
          <p className="mt-2 text-[11.5px] text-[var(--ui-ink-2)]">{c.scheduledOff}</p>
        )}
        {brand.last_scan_error && (
          <p
            className="mt-3 rounded-[8px] border border-red-200 bg-red-50 px-3 py-2 text-[11.5px] text-red-700"
            title={brand.last_scan_error}
          >
            {c.scanFailed} {scanErrorLabel(brand.last_scan_error)}
          </p>
        )}

        {scans.length === 0 ? (
          <p className="mt-4 rounded-[8px] border border-dashed border-[var(--ui-line-strong)] bg-[var(--ui-sunken)]/25 p-5 text-center text-[12px] text-[var(--ui-ink-2)]">
            {c.scansEmpty}
          </p>
        ) : (
          <div className="mt-4 overflow-hidden rounded-[8px] border border-[var(--ui-line)]">
            <div className="overflow-x-auto">
              <table className="w-full min-w-[760px] border-collapse text-start text-[11.5px]">
                <thead className="bg-[var(--ui-sunken)]/50">
                  <tr className="border-b border-[var(--ui-line)] text-[10px] uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                    <th className="px-3 py-2.5 text-start font-bold">{c.scanWhen}</th>
                    <th className="px-3 py-2.5 text-start font-bold">{c.scanSource}</th>
                    <th className="px-3 py-2.5 text-start font-bold">{c.scanStatus}</th>
                    <th className="px-3 py-2.5 text-start font-bold">{c.scanQueries}</th>
                    <th className="px-3 py-2.5 text-start font-bold">{c.scanCandidates}</th>
                    <th className="px-3 py-2.5 text-start font-bold">{c.scanNewAlerts}</th>
                    <th className="px-3 py-2.5 text-start font-bold">{c.scanResult}</th>
                    <th className="px-3 py-2.5 text-start font-bold">{c.scanDetails}</th>
                  </tr>
                </thead>
                <tbody>
                  {pagedScans.map((scan) => {
                    const ok = scan.status === "ok";
                    return (
                      <tr
                        key={scan.id}
                        className="border-b border-[var(--ui-line)]/70 last:border-0 hover:bg-[var(--ui-sunken)]/20"
                      >
                        <td className="whitespace-nowrap px-3 py-2.5 align-top text-[var(--ui-ink-2)]">
                          {formatWhen(scan.created_at, c.never, locale)}
                        </td>
                        <td className="px-3 py-2.5 align-top text-[var(--ui-ink-2)]">
                          {sourceLabel(scan.source)}
                        </td>
                        <td className="whitespace-nowrap px-3 py-2.5 align-top">
                          <span
                            className={`inline-flex rounded-full px-2 py-0.5 text-[10px] font-bold ${
                              ok
                                ? "bg-emerald-500/10 text-emerald-700"
                                : "bg-red-100 text-red-700"
                            }`}
                          >
                            {ok ? c.statusOk : c.statusFailed}
                          </span>
                        </td>
                        <td className="px-3 py-2.5 align-top font-semibold text-[var(--ui-text)]">
                          {scan.queries}
                        </td>
                        <td className="px-3 py-2.5 align-top font-semibold text-[var(--ui-text)]">
                          {scan.candidates}
                        </td>
                        <td className="px-3 py-2.5 align-top font-semibold text-[var(--ui-text)]">
                          {scan.alerts_created}
                        </td>
                        <td className="max-w-[340px] px-3 py-2.5 align-top">
                          {!ok ? (
                            <span
                              className="break-words text-red-600"
                              title={scan.error || undefined}
                            >
                              {scanErrorLabel(scan.error) || c.scanFailed}
                            </span>
                          ) : (
                            <div className="space-y-1">
                              {scan.website_error && (
                                <span className="block break-words text-[10.5px] font-semibold text-amber-800">
                                  {scan.website_error}
                                </span>
                              )}
                              {scan.alerts_created === 0 ? (
                                <span className="text-[var(--ui-ink-2)]">
                                  {c.scanResultClean}
                                </span>
                              ) : (
                                <>
                                  <span className="block text-[10.5px] font-semibold text-[var(--ui-ink-2)]">
                                    {c.scanResultAlerts.replace(
                                      "{n}",
                                      String(scan.alerts_created),
                                    )}
                                  </span>
                                  <ul className="space-y-0.5">
                                    {scan.alerts.slice(0, 5).map((item, idx) => (
                                      <li
                                        key={`${scan.id}-${item.id || idx}`}
                                        className="text-[10.5px] text-[var(--ui-text)]"
                                      >
                                        <strong>
                                          {alertTypeLabel(item.type || "", c)}
                                        </strong>
                                        : {item.name || item.place_id || "—"}
                                      </li>
                                    ))}
                                  </ul>
                                </>
                              )}
                            </div>
                          )}
                        </td>
                        <td className="whitespace-nowrap px-3 py-2.5 align-top">
                          <Link
                            href={`/dashboard/guard/scans/${encodeURIComponent(scan.id)}`}
                            className="inline-flex h-8 items-center rounded-[8px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-2.5 text-[11px] font-bold text-deep-violet transition hover:bg-deep-violet/5"
                          >
                            {c.viewScanDetails} →
                          </Link>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 py-2.5 text-[11px]">
              <span className="font-semibold text-[var(--ui-ink-2)]">
                {c.scansShowing
                  .replace("{from}", String(scans.length ? scansStart + 1 : 0))
                  .replace("{to}", String(Math.min(scans.length, scansStart + scansPageSize)))
                  .replace("{total}", String(scans.length))}
              </span>
              <div className="flex flex-wrap items-center gap-2">
                <label className="inline-flex items-center gap-1.5 font-semibold text-[var(--ui-ink-2)]">
                  {c.scansPerPage}
                  <select
                    value={scansPageSize}
                    aria-label={c.scansPerPage}
                    onChange={(e) => {
                      setScansPageSize(Number(e.target.value));
                      setScansPage(1);
                    }}
                    className="rounded-[6px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2 py-1 text-[11px] font-semibold text-[var(--ui-text)] outline-none focus:border-deep-violet/40"
                  >
                    {[10, 20, 30, 40, 50].map((n) => (
                      <option key={n} value={n}>
                        {n}
                      </option>
                    ))}
                  </select>
                </label>
                <nav
                  aria-label={c.scansPaginationAria}
                  className="flex items-center gap-1.5"
                >
                  <button
                    type="button"
                    onClick={() => setScansPage(safeScansPage - 1)}
                    disabled={safeScansPage <= 1}
                    className="rounded-[6px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2.5 py-1 font-semibold text-[var(--ui-text)] transition hover:bg-[var(--ui-sunken)] disabled:opacity-40"
                  >
                    {c.scansPrev}
                  </button>
                  <span className="font-semibold text-[var(--ui-ink-2)]">
                    {c.scansPageOf
                      .replace("{page}", String(safeScansPage))
                      .replace("{pages}", String(scansTotalPages))}
                  </span>
                  <button
                    type="button"
                    onClick={() => setScansPage(safeScansPage + 1)}
                    disabled={safeScansPage >= scansTotalPages}
                    className="rounded-[6px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2.5 py-1 font-semibold text-[var(--ui-text)] transition hover:bg-[var(--ui-sunken)] disabled:opacity-40"
                  >
                    {c.scansNext}
                  </button>
                </nav>
              </div>
            </div>
          </div>
        )}
      </div>

      {/* 04. Suspicious listings */}
      {showAlerts && (
      <div className={CARD_CLASS}>
        <SectionHeader step="03" title={c.alertsTitle} description={c.alertsHint} />

        <div className="mt-4 flex flex-wrap items-center gap-x-5 gap-y-2 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-2.5">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="me-1 text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
              {c.filterType}
            </span>
            {[
              ["", c.all],
              ["FAKE_LISTING", c.fakeListing],
              ["DUPLICATE_LISTING", c.duplicateListing],
              ["REVIEW_ANOMALY", c.reviewAnomaly],
              ["SUSPICIOUS_MEDIA", c.mediaAlert],
              ["DATA_TAMPERED", c.tampered],
              ["LOOKALIKE_DOMAIN", c.lookalike],
              ["WEBSITE_IMPERSONATION", c.impersonation],
              ["UNAUTHORIZED_AGENT_SITE", c.agentSite],
              ["UNEXPECTED_SUBDOMAIN", c.unexpectedSubdomain],
            ].map(([value, label]) => (
              <button
                key={value}
                type="button"
                onClick={() => setAlertType(value)}
                aria-pressed={alertType === value}
                className={`rounded-full px-2.5 py-1 text-[10.5px] font-bold transition ${
                  alertType === value
                    ? "bg-deep-violet text-white"
                    : "text-[var(--ui-ink-2)] hover:bg-[var(--ui-surface)]"
                }`}
              >
                {label}
              </button>
            ))}
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="me-1 text-[10px] font-bold uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
              {c.filterStatus}
            </span>
            {[
              ["OPEN", c.open],
              ["REPORTED", c.reported],
              ["RESOLVED", c.resolved],
              ["IGNORED", c.ignored],
              ["ALL", c.all],
            ].map(([value, label]) => (
              <button
                key={value}
                type="button"
                onClick={() => setAlertStatus(value)}
                aria-pressed={alertStatus === value}
                className={`rounded-full px-2.5 py-1 text-[10.5px] font-bold transition ${
                  alertStatus === value
                    ? "bg-ink text-white dark:bg-fog dark:text-ink"
                    : "text-[var(--ui-ink-2)] hover:bg-[var(--ui-surface)]"
                }`}
              >
                {label}
              </button>
            ))}
          </div>
        </div>

        <div className="mt-3 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-3 text-[11px] leading-relaxed text-[var(--ui-ink-2)]">
          <p className="font-bold text-[var(--ui-text)]">{c.actionsInfoTitle}</p>
          <p className="mt-1">{c.actionsInfo}</p>
        </div>

        {!alertsQuery.isPending && !alertsQuery.isError && alerts.length > 0 && (
          <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-2.5 shadow-[0_12px_30px_-28px_rgba(26,18,48,0.45)] dark:shadow-none">
            <label className="inline-flex items-center gap-2 text-[11.5px] font-semibold text-[var(--ui-text)]">
              <input
                type="checkbox"
                checked={allSelected}
                onChange={toggleSelectAll}
                aria-label={c.selectAll}
                disabled={selectableAlerts.length === 0 || busy !== null}
                className="h-4 w-4 accent-[var(--ui-ink)] disabled:opacity-30"
              />
              {c.selectAll}
              <span className="font-normal text-[var(--ui-ink-2)]">
                ({selectableAlerts.length})
              </span>
            </label>
            {selectedCount > 0 ? (
              <div
                role="toolbar"
                aria-label={c.selectedCount.replace("{n}", String(selectedCount))}
                className="flex flex-wrap items-center gap-2"
              >
                <span className="rounded-full bg-deep-violet/10 px-2.5 py-1 text-[10.5px] font-bold text-deep-violet">
                  {c.selectedCount.replace("{n}", String(selectedCount))}
                </span>
                <button
                  type="button"
                  onClick={() => void bulkUpdateStatus("REPORTED")}
                  disabled={busy !== null || selectedOpenCount === 0}
                  className={SECONDARY_BUTTON}
                >
                  {c.markReported}
                </button>
                <button
                  type="button"
                  onClick={() => void bulkUpdateStatus("RESOLVED")}
                  disabled={busy !== null}
                  className="inline-flex h-8 items-center justify-center rounded-[8px] border border-deep-violet/30 bg-deep-violet/[0.06] px-3 text-[11.5px] font-bold text-deep-violet transition hover:bg-deep-violet/10 active:translate-y-px disabled:opacity-50"
                >
                  {c.markResolved}
                </button>
                <button
                  type="button"
                  onClick={() => void bulkWhitelist()}
                  disabled={
                    busy !== null ||
                    selectedFakeCount + selectedWebsiteCount === 0
                  }
                  title={selectedWebsiteOnly ? c.tipWebsiteWhitelist : c.tipWhitelist}
                  className={SECONDARY_BUTTON}
                >
                  {selectedWebsiteOnly ? c.websiteWhitelist : c.whitelistAlert}
                </button>
                <button
                  type="button"
                  onClick={() => setSelectedAlertIds(new Set())}
                  className="px-1 text-[11px] font-bold text-[var(--ui-ink-2)] hover:text-deep-violet hover:underline"
                >
                  {c.clearSelection}
                </button>
              </div>
            ) : (
              <span className="text-[10.5px] text-[var(--ui-ink-2)]">{c.bulkHint}</span>
            )}
          </div>
        )}

        {alertsQuery.isPending ? (
          <p className="mt-4 text-[12px] text-[var(--ui-ink-2)]">{c.loading}</p>
        ) : alertsQuery.isError ? (
          <p className="mt-4 text-[12px] text-red-600">
            {c.loadFailed}{" "}
            <button type="button" onClick={() => void alertsQuery.refetch()} className="font-bold underline">
              {c.retry}
            </button>
          </p>
        ) : alerts.length === 0 ? (
          <p className="mt-4 rounded-[8px] border border-dashed border-[var(--ui-line-strong)] bg-[var(--ui-sunken)]/25 p-5 text-center text-[12px] text-[var(--ui-ink-2)]">
            {filteredAlerts ? c.noAlertsFiltered : c.noAlerts}
          </p>
        ) : (
          <ul className="mt-4 space-y-3">
            {alerts.map((alert) => {
              const detected = alert.detected_value || {};
              const expected = alert.expected_value || {};
              const rawChanges = Array.isArray(detected.changes)
                ? (detected.changes as {
                    field?: string;
                    label?: string;
                    old?: unknown;
                    new?: unknown;
                    origin?: string;
                    change_id?: string;
                  }[])
                : [];
              const alertOrigin =
                typeof detected.origin === "string" && detected.origin
                  ? detected.origin
                  : rawChanges.length
                    ? "listing_changed"
                    : "";
              const normalizedChanges = rawChanges
                .map((item) => {
                  const origin = item.origin || alertOrigin;
                  const oldText = formatGuardValue(
                    item.field,
                    item.old,
                    locale,
                    guardValueLabels,
                  );
                  const newText = formatGuardValue(
                    item.field,
                    item.new,
                    locale,
                    guardValueLabels,
                  );
                  const sameDisplay =
                    oldText === newText &&
                    !(isEmptyGuardValue(item.old) && isEmptyGuardValue(item.new));
                  const pendingLike =
                    origin === "pending_edit" || origin === "diff_mask";
                  const pendingFlag =
                    pendingLike &&
                    (sameDisplay ||
                      isEmptyGuardValue(item.new) ||
                      guardValueCanonical(item.old) ===
                        guardValueCanonical(item.new));
                  return {
                    ...item,
                    origin,
                    oldText,
                    newText,
                    pendingLike,
                    pendingFlag,
                    sameDisplay,
                  };
                })
                .filter(
                  (item) =>
                    item.pendingFlag ||
                    !(
                      item.sameDisplay ||
                      (isEmptyGuardValue(item.old) &&
                        isEmptyGuardValue(item.new))
                    ),
                );
              const realChanges = normalizedChanges.filter(
                (item) => !item.pendingFlag,
              );
              const pendingFlags = normalizedChanges.filter(
                (item) => item.pendingFlag,
              );
              const originKey =
                alertOrigin || normalizedChanges[0]?.origin || "";
              const isWebsite = isWebsiteAlert(alert.alert_type);
              const fake = alert.alert_type === "FAKE_LISTING";
              const duplicate = alert.alert_type === "DUPLICATE_LISTING";
              const impersonation =
                alert.alert_type === "WEBSITE_IMPERSONATION";
              const media = alert.alert_type === "SUSPICIOUS_MEDIA";
              const mediaSource = String(detected.media_source || "");
              const mediaSourceLabel =
                mediaSource === "review" ? c.mediaSourceReview : c.mediaSourceGallery;
              const mediaBranchPlaceId =
                typeof detected.branch_place_id === "string"
                  ? detected.branch_place_id
                  : "";
              const rawMediaUrl =
                typeof detected.media_url === "string" ? detected.media_url : null;
              const mediaUrl =
                media &&
                rawMediaUrl &&
                (rawMediaUrl.startsWith("/media-files/") ||
                  rawMediaUrl.startsWith("https://"))
                  ? resolveMediaUrl(rawMediaUrl)
                  : null;
              const mediaCategories = Array.isArray(detected.categories)
                ? (detected.categories as unknown[]).map((item) => String(item))
                : [];
              const mediaSummary =
                typeof detected.summary === "string" ? detected.summary : "";
              const mediaReasons = Array.isArray(detected.reasons)
                ? (detected.reasons as unknown[]).map((item) => String(item))
                : [];
              const mediaConfidence =
                typeof detected.confidence === "number"
                  ? detected.confidence
                  : null;
              const mediaSha =
                typeof detected.content_sha256 === "string"
                  ? detected.content_sha256
                  : "";
              const previewWithheld = Boolean(detected.preview_withheld);
              const googleMediaName =
                typeof detected.google_media_name === "string"
                  ? detected.google_media_name
                  : "";
              const canDeleteGalleryMedia =
                media &&
                mediaSource === "gallery" &&
                Boolean(alert.channel_id) &&
                googleMediaName.startsWith("accounts/");
              const maps = isWebsite
                ? null
                : mapsPlaceUrl(media ? mediaBranchPlaceId : alert.place_id) ??
                  safeHttpUrl(alert.google_maps_uri);
              const report = safeHttpUrl(alert.report_url);
              const websiteDomain = String(
                detected.domain || (alert.place_id || "").replace(/^web:/, ""),
              );
              const rawWebsiteUrl =
                alert.website_url ??
                (typeof detected.url === "string" ? detected.url : null);
              const websiteUrl = safeHttpUrl(rawWebsiteUrl);
              const registrarUrl = websiteDomain
                ? `${REGISTRAR_LOOKUP_URL}${encodeURIComponent(websiteDomain)}`
                : null;
              const websiteSignals = Array.isArray(detected.signals)
                ? (detected.signals as unknown[]).map((item) => String(item))
                : [];
              const officialDomains = Array.isArray(expected.official_domains)
                ? (expected.official_domains as unknown[]).map((item) => String(item))
                : [];
              const approvedDomainList = Array.isArray(expected.approved_domains)
                ? (expected.approved_domains as unknown[]).map((item) => String(item))
                : [];
              return (
                <li
                  key={alert.id}
                  style={{
                    borderInlineStartColor:
                      fake || impersonation || media ? "#B42318" : "#d97706",
                  }}
                  className={`rounded-[8px] border border-s-4 border-[var(--ui-line)] p-4 transition ${
                    selectedAlertIds.has(alert.id)
                      ? "bg-deep-violet/[0.04] ring-1 ring-deep-violet/20"
                      : "bg-[var(--ui-surface)] hover:bg-[var(--ui-sunken)]/15"
                  }`}
                >
                  <div className="flex items-start gap-3">
                    <input
                      type="checkbox"
                      checked={selectedAlertIds.has(alert.id)}
                      onChange={() => toggleAlertSelection(alert.id)}
                      disabled={
                        alert.status === "RESOLVED" ||
                        alert.status === "IGNORED" ||
                        busy !== null
                      }
                      aria-label={c.selectAlertAria.replace(
                        "{name}",
                        alert.listing_name || alert.place_id,
                      )}
                      className="mt-1 h-4 w-4 shrink-0 accent-[var(--ui-ink)] disabled:opacity-30"
                    />
                    <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span
                          className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
                            fake || impersonation || media
                              ? "bg-red-600 text-white"
                              : "bg-amber-600 text-white"
                          }`}
                        >
                          {alertTypeLabel(alert.alert_type, c)}
                        </span>
                        <span className="rounded-full bg-[var(--ui-sunken)] px-2 py-0.5 text-[10px] font-bold text-[var(--ui-ink-2)]">
                          {statusLabel(alert.status)}
                        </span>
                        <span className="text-[10px] font-semibold uppercase tracking-[0.06em] text-[var(--ui-ink-2)]">
                          {severityLabel(alert.severity)}
                        </span>
                        {alert.source && (
                          <span
                            className="rounded-full border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2 py-0.5 text-[10px] font-semibold text-[var(--ui-ink-2)]"
                            title={c.detectedOriginLabel}
                          >
                            {sourceCheckLabel(alert.source)}
                          </span>
                        )}
                      </div>
                      <p className="mt-2 text-[13px] font-bold text-[var(--ui-text)]">
                        {alert.listing_name ||
                          (isWebsite ? websiteDomain : alert.place_id)}
                      </p>
                      {isWebsite ? (
                        <>
                          <p className="mt-0.5 text-[11.5px] font-semibold text-[var(--ui-ink-2)]">
                            {websiteDomain}
                          </p>
                          {typeof detected.description === "string" &&
                            detected.description && (
                              <p className="mt-1 text-[11px] leading-relaxed text-[var(--ui-ink-2)]">
                                {detected.description}
                              </p>
                            )}
                        </>
                      ) : (
                        alert.address && (
                          <p className="mt-0.5 text-[11.5px] text-[var(--ui-ink-2)]">
                            {alert.address}
                          </p>
                        )
                      )}
                      <p className="mt-1 break-all text-[10.5px] text-[var(--ui-ink-2)]">
                        {media ? (
                          <>
                            {c.branchLabel}:{" "}
                            {mediaBranchPlaceId || alert.listing_name || "—"}
                            {" · "}
                            {mediaSourceLabel}
                          </>
                        ) : isWebsite ? (
                          <>
                            {websiteUrl ? (
                              <a
                                href={websiteUrl}
                                target="_blank"
                                rel="noreferrer"
                                className="font-semibold text-deep-violet hover:underline"
                              >
                                {websiteUrl}
                              </a>
                            ) : (
                              websiteDomain
                            )}
                            {alert.source_keyword ? ` · ${alert.source_keyword}` : ""}
                          </>
                        ) : (
                          <>
                            {alert.place_id}
                            {alert.source_keyword ? ` · ${alert.source_keyword}` : ""}
                          </>
                        )}
                      </p>
                    </div>
                    <span className="shrink-0 text-[10.5px] text-[var(--ui-ink-2)]">
                      {formatWhen(alert.last_seen_at, c.never, locale)}
                    </span>
                  </div>

                  {media ? (
                    <div className="mt-3 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-3 text-[11.5px]">
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <p className="font-bold text-[var(--ui-text)]">
                          {c.mediaEvidence}
                        </p>
                        <span className="rounded-full bg-[var(--ui-sunken)] px-2 py-0.5 text-[10px] font-bold text-[var(--ui-ink-2)]">
                          {mediaSourceLabel}
                        </span>
                      </div>
                      <div className="mt-2 grid gap-3 sm:grid-cols-[minmax(0,160px)_minmax(0,1fr)]">
                        {mediaUrl && (
                          <img
                            src={mediaUrl}
                            alt={c.mediaEvidence}
                            className="max-h-40 w-full rounded-[6px] border border-[var(--ui-line)] object-contain"
                          />
                        )}
                        <div className="min-w-0">
                          {previewWithheld && (
                            <p className="mb-1 text-[10.5px] font-semibold text-amber-800">
                              {c.previewWithheld}
                            </p>
                          )}
                          <p className="text-[10px] font-bold uppercase tracking-[0.06em] text-[var(--ui-ink-2)]">
                            {c.mediaCategories}
                          </p>
                          <div className="mt-1 flex flex-wrap gap-1">
                            {mediaCategories.length > 0 ? (
                              mediaCategories.map((category) => (
                                <span
                                  key={category}
                                  className="rounded-full bg-red-100 px-2 py-0.5 text-[10px] font-semibold text-red-800"
                                >
                                  {c.mediaCategoryLabels[category] || category}
                                </span>
                              ))
                            ) : (
                              <span className="text-[var(--ui-ink-2)]">—</span>
                            )}
                          </div>
                          {mediaSummary && (
                            <p className="mt-2 leading-relaxed text-[var(--ui-text)]">
                              {mediaSummary}
                            </p>
                          )}
                          {mediaReasons.length > 0 && (
                            <ul className="mt-1.5 list-disc space-y-0.5 ps-4 text-[11px] leading-relaxed text-[var(--ui-ink-2)]">
                              {mediaReasons.slice(0, 4).map((item, idx) => (
                                <li key={`${alert.id}-media-${idx}`}>{item}</li>
                              ))}
                            </ul>
                          )}
                          <dl className="mt-2 grid gap-1.5 sm:grid-cols-2">
                            {mediaConfidence !== null && (
                              <div>
                                <dt className="font-bold text-[var(--ui-text)]">
                                  {c.mediaConfidence}
                                </dt>
                                <dd className="text-[var(--ui-ink-2)]">
                                  {Math.round(mediaConfidence * 100)}%
                                </dd>
                              </div>
                            )}
                            {mediaSha && (
                              <div className="min-w-0">
                                <dt className="font-bold text-[var(--ui-text)]">
                                  {c.mediaFingerprint}
                                </dt>
                                <dd className="break-all font-sans text-[10px] text-[var(--ui-ink-2)]">
                                  {mediaSha}
                                </dd>
                              </div>
                            )}
                          </dl>
                        </div>
                      </div>
                    </div>
                  ) : fake ? (
                    <dl className="mt-3 grid gap-2 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-3 text-[11.5px] sm:grid-cols-2">
                      <div>
                        <dt className="font-bold text-[var(--ui-text)]">{c.detected}</dt>
                        <dd className="mt-0.5 leading-relaxed text-[var(--ui-ink-2)]">
                          {[
                            detected.phone ? `${c.phone}: ${String(detected.phone)}` : null,
                            detected.website ? `${c.website}: ${String(detected.website)}` : null,
                          ]
                            .filter(Boolean)
                            .join(" · ") || "—"}
                        </dd>
                      </div>
                      <div>
                        <dt className="font-bold text-[var(--ui-text)]">{c.expected}</dt>
                        <dd className="mt-0.5 break-words leading-relaxed text-[var(--ui-ink-2)]">
                          {[
                            Array.isArray(expected.official_phones) && expected.official_phones.length
                              ? `${c.phone}: ${(expected.official_phones as string[]).join(", ")}`
                              : null,
                            Array.isArray(expected.official_websites) && expected.official_websites.length
                              ? `${c.website}: ${(expected.official_websites as string[]).join(", ")}`
                              : null,
                          ]
                            .filter(Boolean)
                            .join(" · ") || "—"}
                        </dd>
                      </div>
                    </dl>
                  ) : isWebsite ? (
                    <div className="mt-3 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-3 text-[11.5px]">
                      <p className="font-bold text-[var(--ui-text)]">{c.websiteEvidence}</p>
                      <div className="mt-1.5 flex flex-wrap gap-1">
                        {websiteSignals.length > 0 ? (
                          websiteSignals.map((signal) => (
                            <span
                              key={signal}
                              className="rounded-full bg-red-100 px-2 py-0.5 text-[10px] font-semibold text-red-800"
                            >
                              {c.signalLabels[signal] || signal}
                            </span>
                          ))
                        ) : (
                          <span className="text-[var(--ui-ink-2)]">—</span>
                        )}
                      </div>
                      <dl className="mt-2.5 grid gap-2 sm:grid-cols-2">
                        {websiteUrl && (
                          <div className="min-w-0">
                            <dt className="font-bold text-[var(--ui-text)]">{c.websiteUrl}</dt>
                            <dd className="mt-0.5 break-all leading-relaxed text-[var(--ui-ink-2)]">
                              <a
                                href={websiteUrl}
                                target="_blank"
                                rel="noreferrer"
                                className="text-deep-violet hover:underline"
                              >
                                {websiteUrl}
                              </a>
                            </dd>
                          </div>
                        )}
                        <div className="min-w-0">
                          <dt className="font-bold text-[var(--ui-text)]">{c.domain}</dt>
                          <dd className="mt-0.5 break-all leading-relaxed text-[var(--ui-ink-2)]">
                            {websiteDomain || "—"}
                          </dd>
                        </div>
                        {typeof detected.registrar === "string" && detected.registrar && (
                          <div className="min-w-0">
                            <dt className="font-bold text-[var(--ui-text)]">{c.registrar}</dt>
                            <dd className="mt-0.5 break-words leading-relaxed text-[var(--ui-ink-2)]">
                              {detected.registrar}
                            </dd>
                          </div>
                        )}
                        {typeof detected.abuse_email === "string" && detected.abuse_email && (
                          <div className="min-w-0">
                            <dt className="font-bold text-[var(--ui-text)]">
                              {c.registrarAbuse}
                            </dt>
                            <dd className="mt-0.5 break-all leading-relaxed text-[var(--ui-ink-2)]">
                              {detected.abuse_email}
                            </dd>
                          </div>
                        )}
                        {typeof detected.domain_created_at === "string" &&
                          detected.domain_created_at && (
                            <div className="min-w-0">
                              <dt className="font-bold text-[var(--ui-text)]">
                                {c.domainCreated}
                              </dt>
                              <dd className="mt-0.5 break-words leading-relaxed text-[var(--ui-ink-2)]">
                                {detected.domain_created_at}
                                {typeof detected.domain_age_days === "number"
                                  ? ` · ${c.domainAgeDays.replace(
                                      "{n}",
                                      String(detected.domain_age_days),
                                    )}`
                                  : ""}
                              </dd>
                            </div>
                          )}
                        {typeof detected.web_risk_flagged === "boolean" && (
                          <div className="min-w-0">
                            <dt className="font-bold text-[var(--ui-text)]">
                              {c.webRiskStatus}
                            </dt>
                            <dd
                              className={`mt-0.5 leading-relaxed ${
                                detected.web_risk_flagged
                                  ? "font-semibold text-red-700"
                                  : "text-[var(--ui-ink-2)]"
                              }`}
                            >
                              {detected.web_risk_flagged
                                ? c.webRiskFlagged
                                : c.webRiskClear}
                            </dd>
                          </div>
                        )}
                        {typeof detected.final_url === "string" &&
                          detected.final_url &&
                          detected.final_url !== websiteUrl && (
                            <div className="min-w-0">
                              <dt className="font-bold text-[var(--ui-text)]">
                                {c.finalUrl}
                              </dt>
                              <dd className="mt-0.5 break-all leading-relaxed text-[var(--ui-ink-2)]">
                                {detected.final_url}
                              </dd>
                            </div>
                          )}
                        {typeof detected.http_status === "number" && (
                          <div className="min-w-0">
                            <dt className="font-bold text-[var(--ui-text)]">
                              {c.httpStatus}
                            </dt>
                            <dd className="mt-0.5 leading-relaxed text-[var(--ui-ink-2)]">
                              {detected.http_status}
                            </dd>
                          </div>
                        )}
                        {typeof detected.title === "string" && detected.title && (
                          <div className="min-w-0">
                            <dt className="font-bold text-[var(--ui-text)]">{c.pageTitle}</dt>
                            <dd className="mt-0.5 break-words leading-relaxed text-[var(--ui-ink-2)]">
                              {detected.title}
                            </dd>
                          </div>
                        )}
                        <div className="min-w-0">
                          <dt className="font-bold text-[var(--ui-text)]">{c.expectedWebsites}</dt>
                          <dd className="mt-0.5 break-words leading-relaxed text-[var(--ui-ink-2)]">
                            {[
                              officialDomains.length
                                ? `${c.officialDomains}: ${officialDomains.join(", ")}`
                                : null,
                              approvedDomainList.length
                                ? `${c.approvedDomainsLabel}: ${approvedDomainList.join(", ")}`
                                : null,
                            ]
                              .filter(Boolean)
                              .join(" · ") || "—"}
                          </dd>
                        </div>
                      </dl>
                    </div>
                  ) : normalizedChanges.length > 0 ? (
                    <div className="mt-3 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-3 text-[11.5px]">
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div>
                          {realChanges.length > 0 && (
                            <p className="font-bold text-[var(--ui-text)]">
                              {realChanges.length === 1
                                ? c.changesCountOne
                                : c.changesCountMany.replace(
                                    "{n}",
                                    String(realChanges.length),
                                  )}
                            </p>
                          )}
                          <p className="mt-0.5 text-[10.5px] font-semibold text-amber-800">
                            {c.detectedOriginLabel}: {originLabel(originKey)}
                          </p>
                        </div>
                        {pendingFlags.length > 0 && (
                          <span className="rounded-full bg-amber-100 px-2 py-0.5 text-[10px] font-bold text-amber-900">
                            {c.pendingFlagsCount.replace(
                              "{n}",
                              String(pendingFlags.length),
                            )}
                          </span>
                        )}
                      </div>
                      {realChanges.length > 0 && (
                        <ul className="mt-2.5 space-y-2">
                          {realChanges.map((item, idx) => {
                            const rowKey = `${alert.id}-${idx}`;
                            const expanded = expandedChangeKeys.has(rowKey);
                            const long =
                              (item.oldText?.length ?? 0) > 140 ||
                              (item.newText?.length ?? 0) > 140;
                            return (
                              <li
                                key={`${alert.id}-${item.field || "field"}-${idx}`}
                                className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-2.5"
                              >
                                <div className="flex flex-wrap items-center gap-1.5">
                                  <strong className="text-[var(--ui-text)]">
                                    {item.label || item.field || "—"}
                                  </strong>
                                  {item.pendingLike && (
                                    <span className="rounded-full bg-amber-100 px-1.5 py-0.5 text-[9.5px] font-bold text-amber-900">
                                      {item.origin === "pending_edit"
                                        ? c.pendingEditFlag
                                        : c.diffMaskFlag}
                                    </span>
                                  )}
                                </div>
                                {long ? (
                                  <>
                                    <div className="mt-1.5 grid gap-2 sm:grid-cols-2">
                                      <div className="min-w-0">
                                        <p className="text-[10px] font-bold uppercase tracking-[0.06em] text-red-700">
                                          {c.beforeLabel}
                                        </p>
                                        <p
                                          className={`mt-0.5 whitespace-pre-line break-words text-[11px] leading-relaxed text-[var(--ui-ink-2)] ${
                                            expanded ? "" : "line-clamp-3"
                                          }`}
                                          dir="auto"
                                        >
                                          {item.oldText || "—"}
                                        </p>
                                      </div>
                                      <div className="min-w-0">
                                        <p className="text-[10px] font-bold uppercase tracking-[0.06em] text-emerald-700">
                                          {c.afterLabel}
                                        </p>
                                        <p
                                          className={`mt-0.5 whitespace-pre-line break-words text-[11px] leading-relaxed text-[var(--ui-text)] ${
                                            expanded ? "" : "line-clamp-3"
                                          }`}
                                          dir="auto"
                                        >
                                          {item.newText || c.valueNotPublished}
                                        </p>
                                      </div>
                                    </div>
                                    <button
                                      type="button"
                                      onClick={() =>
                                        toggleExpandedChange(rowKey)
                                      }
                                      className="mt-1 text-[10.5px] font-bold text-deep-violet hover:underline"
                                    >
                                      {expanded
                                        ? c.showLessValue
                                        : c.showFullValue}
                                    </button>
                                  </>
                                ) : (
                                  <p
                                    className="mt-1 break-words leading-relaxed"
                                    dir="auto"
                                  >
                                    <span className="text-red-700 line-through">
                                      {item.oldText || "—"}
                                    </span>
                                    {" → "}
                                    <span className="font-semibold text-[var(--ui-text)]">
                                      {item.newText || "—"}
                                    </span>
                                  </p>
                                )}
                              </li>
                            );
                          })}
                        </ul>
                      )}
                      {pendingFlags.length > 0 && (
                        <ul className="mt-2.5 space-y-1.5">
                          {pendingFlags.map((item, idx) => (
                            <li
                              key={`${alert.id}-pending-${item.field || "field"}-${idx}`}
                              className="flex flex-wrap items-start justify-between gap-2 rounded-[8px] border border-amber-200 bg-amber-50 px-2.5 py-2"
                            >
                              <div className="min-w-0">
                                <p className="font-bold text-[var(--ui-text)]">
                                  {item.label || item.field || "—"}
                                </p>
                                <p
                                  className="mt-0.5 break-words text-[11px] text-[var(--ui-ink-2)]"
                                  dir="auto"
                                >
                                  {item.oldText ||
                                    item.newText ||
                                    c.valueNotPublished}
                                </p>
                              </div>
                              <span className="shrink-0 rounded-full bg-amber-100 px-2 py-0.5 text-[10px] font-bold text-amber-900">
                                {item.origin === "pending_edit"
                                  ? c.pendingEditFlag
                                  : c.diffMaskFlag}
                              </span>
                            </li>
                          ))}
                        </ul>
                      )}
                      <p className="mt-2.5 text-[10.5px] leading-relaxed text-[var(--ui-ink-2)]">
                        {c.originNote}
                      </p>
                    </div>
                  ) : null}

                  <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-[var(--ui-line)] pt-3 text-[11.5px]">
                    {isWebsite ? (
                      <>
                        <Link
                          href={`/dashboard/guard/alerts/${encodeURIComponent(alert.id)}/report-guide`}
                          className={SECONDARY_BUTTON}
                        >
                          {c.reportGuide}
                        </Link>
                        {websiteUrl && (
                          <a
                            href={websiteUrl}
                            target="_blank"
                            rel="noreferrer"
                            title={c.tipWebsiteOpen}
                            className={SECONDARY_BUTTON}
                          >
                            {c.openWebsite}
                          </a>
                        )}
                        {report && (
                          <a
                            href={report}
                            target="_blank"
                            rel="noreferrer"
                            title={c.tipWebsiteReport}
                            className={PRIMARY_BUTTON}
                          >
                            {c.reportSafeBrowsing}
                          </a>
                        )}
                        {registrarUrl && (
                          <a
                            href={registrarUrl}
                            target="_blank"
                            rel="noreferrer"
                            title={c.tipRegistrar}
                            className={SECONDARY_BUTTON}
                          >
                            {c.findRegistrar}
                          </a>
                        )}
                        {websiteDomain && (
                          <button
                            type="button"
                            onClick={() => void copyDomain(websiteDomain)}
                            disabled={busy !== null}
                            className={SECONDARY_BUTTON}
                          >
                            {c.copyDomain}
                          </button>
                        )}
                      </>
                    ) : (
                      <>
                        <Link
                          href={`/dashboard/guard/alerts/${encodeURIComponent(alert.id)}/report-guide`}
                          className={SECONDARY_BUTTON}
                        >
                          {c.reportGuide}
                        </Link>
                        {maps && (
                          <a
                            href={maps}
                            target="_blank"
                            rel="noreferrer"
                            title={c.tipGoogleMaps}
                            className={SECONDARY_BUTTON}
                          >
                            {c.googleMaps}
                          </a>
                        )}
                        {report && !duplicate && (
                          <a
                            href={report}
                            target="_blank"
                            rel="noreferrer"
                            title={c.tipGoogleReport}
                            className={PRIMARY_BUTTON}
                          >
                            {c.googleReport}
                          </a>
                        )}
                      </>
                    )}
                    {alert.status === "OPEN" && (
                      <button
                        type="button"
                        title={c.tipMarkReported}
                        onClick={() => void setAlert(alert.id, "REPORTED")}
                        disabled={busy !== null}
                        className={SECONDARY_BUTTON}
                      >
                        {c.markReported}
                      </button>
                    )}
                    {alert.status !== "RESOLVED" && alert.status !== "IGNORED" && (
                      <button
                        type="button"
                        title={c.tipMarkResolved}
                        onClick={() => void setAlert(alert.id, "RESOLVED")}
                        disabled={busy !== null}
                        className="inline-flex h-8 items-center justify-center rounded-[8px] border border-deep-violet/30 bg-deep-violet/[0.06] px-3 text-[11.5px] font-bold text-deep-violet transition hover:bg-deep-violet/10 active:translate-y-px disabled:opacity-50"
                      >
                        {c.markResolved}
                      </button>
                    )}
                    {media &&
                      alert.status !== "IGNORED" &&
                      alert.status !== "RESOLVED" && (
                        <button
                          type="button"
                          title={c.tipIgnoreMedia}
                          onClick={() => void setAlert(alert.id, "IGNORED")}
                          disabled={busy !== null}
                          className={SECONDARY_BUTTON}
                        >
                          {c.ignoreMedia}
                        </button>
                      )}
                    {canDeleteGalleryMedia &&
                      alert.status !== "RESOLVED" &&
                      alert.status !== "IGNORED" &&
                      (deleteConfirmId === alert.id ? (
                        <span className="inline-flex flex-wrap items-center gap-1.5 rounded-[8px] border border-red-200 bg-red-50 px-2.5 py-1.5 text-[10.5px] leading-snug text-red-800">
                          <span>{c.deleteMediaConfirm}</span>
                          <button
                            type="button"
                            onClick={() => void deleteMedia(alert.id)}
                            disabled={busy !== null}
                            className="inline-flex h-7 items-center rounded-[6px] bg-red-600 px-2 text-[10.5px] font-bold text-white disabled:opacity-50"
                          >
                            {c.confirmDelete}
                          </button>
                          <button
                            type="button"
                            onClick={() => setDeleteConfirmId(null)}
                            disabled={busy !== null}
                            className={SECONDARY_BUTTON}
                          >
                            {c.cancel}
                          </button>
                        </span>
                      ) : (
                        <button
                          type="button"
                          title={c.tipDeleteMedia}
                          onClick={() => setDeleteConfirmId(alert.id)}
                          disabled={busy !== null}
                          className="inline-flex h-8 items-center justify-center rounded-[8px] border border-red-300 bg-red-50 px-3 text-[11.5px] font-bold text-red-700 transition hover:bg-red-100 active:translate-y-px disabled:opacity-50"
                        >
                          {c.deleteMedia}
                        </button>
                      ))}
                    {media && mediaSource === "review" && (
                      <span className="text-[10.5px] text-[var(--ui-ink-2)]">
                        {c.mediaDeleteReviewHint}
                      </span>
                    )}
                    {(fake || isWebsite) &&
                      alert.status !== "IGNORED" &&
                      alert.status !== "RESOLVED" && (
                        <button
                          type="button"
                          title={isWebsite ? c.tipWebsiteWhitelist : c.tipWhitelist}
                          onClick={() => void whitelistAlert(alert.id)}
                          disabled={busy !== null}
                          className={SECONDARY_BUTTON}
                        >
                          {isWebsite ? c.websiteWhitelist : c.whitelistAlert}
                        </button>
                      )}
                    {!media && !fake && !isWebsite && alert.channel_id && (
                      <Link
                        href={`/dashboard/guard/locations/${encodeURIComponent(alert.channel_id)}`}
                        title={c.tipViewChanges}
                        className="ms-1 font-bold text-deep-violet hover:underline"
                      >
                        {c.viewChanges}
                      </Link>
                    )}
                  </div>
                    </div>
                    <AlertCaseEditor
                      alert={alert}
                      copy={c}
                      busy={busy !== null}
                      onSave={(payload) => void saveCase(alert.id, payload)}
                    />
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </div>
      )}

      {/* 01. Add official branch dialog */}
      {addBranchOpen && (
        <div
          className="fixed inset-0 z-[100] flex items-center justify-center bg-ink/50 p-4"
          role="presentation"
          onClick={() => setAddBranchOpen(false)}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="add-branch-title"
            onClick={(event) => event.stopPropagation()}
            className="flex max-h-[90vh] w-full max-w-2xl flex-col overflow-hidden rounded-[12px] border border-[var(--ui-line)] bg-[var(--ui-surface)] shadow-2xl"
          >
            <div className="flex shrink-0 items-start justify-between gap-3 border-b border-[var(--ui-line)] px-4 py-3 sm:px-5">
              <div className="min-w-0">
                <h3 id="add-branch-title" className="text-[15px] font-bold text-[var(--ui-text)]">
                  {c.addBranchTitle}
                </h3>
                <p className="mt-0.5 text-[11.5px] leading-relaxed text-[var(--ui-ink-2)]">
                  {c.branchesHint}
                </p>
              </div>
              <button type="button" onClick={() => setAddBranchOpen(false)} className={SECONDARY_BUTTON}>
                {c.closeDialog}
              </button>
            </div>
            <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-4 sm:p-5">
              <p className="text-[11.5px] leading-relaxed text-[var(--ui-ink-2)]">
                {c.addBranchHow}{" "}
                <a
                  href={PLACE_ID_FINDER_URL}
                  target="_blank"
                  rel="noreferrer"
                  className="font-bold text-deep-violet hover:underline"
                >
                  {c.placeIdFinder} ↗
                </a>
              </p>
              {error && (
                <p role="alert" className="rounded-[8px] border border-red-200 bg-red-50 px-3 py-2 text-[12px] font-semibold text-red-700">
                  {error}
                </p>
              )}
              <form
                className="grid gap-3 sm:grid-cols-2"
                onSubmit={async (e) => {
                  e.preventDefault();
                  if (await addBranch()) setAddBranchOpen(false);
                }}
              >
                <label className={`${FIELD_LABEL} sm:col-span-2`}>
                  {c.placeIdLabel}
                  <input
                    value={branchPlaceId}
                    onChange={(e) => setBranchPlaceId(e.target.value)}
                    placeholder={c.placeIdPh}
                    className="input-field mt-1 w-full"
                    maxLength={255}
                    required
                  />
                </label>
                <label className={FIELD_LABEL}>
                  {c.officialNameLabel}
                  <input
                    value={branchName}
                    onChange={(e) => setBranchName(e.target.value)}
                    placeholder={c.officialNamePh}
                    className="input-field mt-1 w-full"
                    maxLength={255}
                  />
                </label>
                <label className={FIELD_LABEL}>
                  {c.officialPhoneLabel}
                  <input
                    value={branchPhone}
                    onChange={(e) => setBranchPhone(e.target.value)}
                    placeholder={c.officialPhonePh}
                    className="input-field mt-1 w-full"
                    maxLength={40}
                  />
                </label>
                <label className={`${FIELD_LABEL} sm:col-span-2`}>
                  {c.officialWebsiteLabel}
                  <input
                    value={branchWebsite}
                    onChange={(e) => setBranchWebsite(e.target.value)}
                    placeholder={c.officialWebsitePh}
                    className="input-field mt-1 w-full"
                    maxLength={500}
                  />
                </label>
                <div className="flex items-center justify-end gap-2 sm:col-span-2">
                  <button
                    type="button"
                    onClick={() => setAddBranchOpen(false)}
                    className={SECONDARY_BUTTON}
                  >
                    {c.closeDialog}
                  </button>
                  <button
                    type="submit"
                    disabled={busy !== null || !branchPlaceId.trim()}
                    className={PRIMARY_BUTTON}
                  >
                    {busy === "branch-add" ? c.saving : c.addBranch}
                  </button>
                </div>
              </form>
            </div>
          </div>
        </div>
      )}

      {/* Information at the bottom */}
      {showGuide && (
      <div className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-4 sm:p-5">
        <SectionHeader title={c.howTitle} />
        <div className="mt-4 grid gap-3 md:grid-cols-2">
          {c.howSteps.map((step, index) => (
            <div
              key={step}
              className="flex gap-2.5 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-sunken)]/30 p-3"
            >
              <span className="mt-0.5 inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-deep-violet text-[10.5px] font-bold text-white">
                {index + 1}
              </span>
              <span className="text-[11.5px] leading-relaxed text-[var(--ui-ink-2)]">
                {step}
              </span>
            </div>
          ))}
        </div>
        <p className="mt-3 border-t border-[var(--ui-line)] pt-3 text-[11px] leading-relaxed text-[var(--ui-ink-2)]">
          {c.howFootnote}
        </p>
      </div>
      )}
    </section>
  );
}
