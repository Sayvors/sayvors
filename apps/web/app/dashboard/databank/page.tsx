"use client";

import Link from "next/link";
import { useEffect, useState, Fragment, useMemo } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  listDatabanks,
  deleteDatabank,
  listDocuments,
  listCrawlSources,
  uploadFile,
  previewCrawl,
  createCrawlSource,
  fetchActivity,
  retryDocuments,
  previewDocument,
  type DatabankDoc,
  type DocumentPreview,
  type CrawlSourceStatus,
  type ActivityEvent,
} from "@/lib/api-rag";
import {
  getBusinessProfile,
  saveBusinessProfile,
  regenerateBusinessProfile,
  type BusinessProfileData,
} from "@/lib/api-business-profile";
import BusinessDetailsSection from "@/components/databank/BusinessDetailsSection";
import IntakeProgressCard from "@/components/databank/IntakeProgressCard";
import PlanRequiredCard from "@/components/billing/PlanRequiredCard";
import { useFeatureEnabled } from "@/lib/use-feature";
import { useI18n } from "@/lib/i18n/I18nProvider";

type Databank = {
  id: string;
  name: string;
  description?: string;
  accent_color?: string;
  doc_count?: number;
  total_size?: number;
};

function formatBytes(bytes = 0): string {
  if (!bytes) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  const size = Math.floor(Math.log(bytes) / Math.log(1024));
  const value = bytes / 1024 ** size;
  return `${value.toFixed(1)} ${units[size]}`;
}

function fill(s: string, vars: Record<string, string | number>): string {
  return Object.entries(vars).reduce(
    (out, [k, v]) => out.replaceAll(`{${k}}`, String(v)),
    s,
  );
}

type BadgeLabels = {
  ready: string;
  processing: string;
  queued: string;
  failed: string;
  unknown: string;
  waiting: string;
};

function StatusBadge({ status, labels }: { status?: string; labels: BadgeLabels }) {
  const base = "inline-flex items-center gap-1.5 rounded-[8px] px-2.5 py-1 text-[10px] font-bold tracking-wide";
  if (status === "ready" || status === "completed" || status === "processed") {
    return (
      <span className={`${base} bg-emerald/10 text-emerald ring-1 ring-emerald/30`}>
        <span className="h-1.5 w-1.5 rounded-full bg-emerald" />
        {labels.ready}
      </span>
    );
  }
  if (status === "processing") {
    return (
      <span className={`${base} bg-amber/10 text-amber ring-1 ring-amber/30`}>
        <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-amber" />
        {labels.processing}
      </span>
    );
  }
  if (status === "pending" || status === "queued") {
    return (
      <span
        title={labels.waiting}
        className={`${base} bg-sky/10 text-sky ring-1 ring-sky/30`}
      >
        <span className="h-1.5 w-1.5 rounded-full bg-sky" />
        {labels.queued}
      </span>
    );
  }
  if (status === "failed") {
    return (
      <span className={`${base} bg-red-50 text-red-600 ring-1 ring-red-200`}>
        <span className="h-1.5 w-1.5 rounded-full bg-red-500" />
        {labels.failed}
      </span>
    );
  }
  return (
    <span className={`${base} bg-foreground/5 text-foreground/40`}>
      {status || labels.unknown}
    </span>
  );
}

function FileIcon({ type }: { type?: string }) {
  const t = (type || "").toLowerCase();
  if (t.includes("pdf")) {
    return (
      <span className="flex h-8 w-8 items-center justify-center rounded-[8px] bg-red-50 text-red-600 ring-1 ring-red-200">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" className="h-4 w-4">
          <path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8z" />
          <path d="M14 2v6h6" />
          <path d="M10 13H8v4h2a2 2 0 000-4z M14 13h-1v4h1a2 2 0 002-2 2 2 0 00-2-2z" />
        </svg>
      </span>
    );
  }
  if (t.includes("csv") || t.includes("xls")) {
    return (
      <span className="flex h-8 w-8 items-center justify-center rounded-[8px] bg-emerald/10 text-emerald ring-1 ring-emerald/30">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" className="h-4 w-4">
          <path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8z" />
          <path d="M14 2v6h6" />
          <path d="M8 14h8M8 17h8" />
        </svg>
      </span>
    );
  }
  if (t.includes("doc")) {
    return (
      <span className="flex h-8 w-8 items-center justify-center rounded-[8px] bg-sky/10 text-sky ring-1 ring-sky/30">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" className="h-4 w-4">
          <path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8z" />
          <path d="M14 2v6h6" />
          <path d="M8 13h6M8 17h6" />
        </svg>
      </span>
    );
  }
  return (
    <span className="flex h-8 w-8 items-center justify-center rounded-[8px] bg-accent-soft text-foreground/40">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" className="h-4 w-4">
        <path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8z" />
        <path d="M14 2v6h6" />
      </svg>
    </span>
  );
}

const PROFILE_FIELD_META = [
  { key: "domain", placeholder: "e.g. Food & Restaurant", textarea: false },
  { key: "products_services", placeholder: "e.g. shawarma, mixed grill, catering", textarea: true },
  { key: "not_offered_and_policies", placeholder: "e.g. no alcohol, halal only, pickup until 11pm", textarea: true },
  { key: "audience_languages", placeholder: "e.g. local families and offices; Arabic & English", textarea: false },
] as const;

function profileFieldLabel(
  key: string,
  fields: { domain: string; offers: string; notOffered: string; audience: string },
): string {
  if (key === "domain") return fields.domain;
  if (key === "products_services") return fields.offers;
  if (key === "not_offered_and_policies") return fields.notOffered;
  return fields.audience;
}

function BusinessProfileCard() {
  const { t } = useI18n();
  const d = t.dashboard.databank.profile;
  const queryClient = useQueryClient();
  const profileQuery = useQuery({
    queryKey: ["business-profile"] as const,
    queryFn: getBusinessProfile,
  });
  const profile = profileQuery.data ?? null;
  const loading = profileQuery.isPending;
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [regenerating, setRegenerating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [form, setForm] = useState<Record<string, string>>({});

  function startEdit() {
    const next: Record<string, string> = {};
    for (const f of PROFILE_FIELD_META) next[f.key] = (profile?.[f.key] as string) ?? "";
    next.summary = profile?.summary ?? "";
    setForm(next);
    setError(null);
    setEditing(true);
  }

  async function handleSave() {
    setSaving(true);
    setError(null);
    try {
      const updated = await saveBusinessProfile(form);
      queryClient.setQueryData(["business-profile"], updated);
      setEditing(false);
    } catch (e) {
      setError(e instanceof Error ? e.message : d.saveFailed);
    } finally {
      setSaving(false);
    }
  }

  async function handleRegenerate() {
    setRegenerating(true);
    setError(null);
    try {
      const updated = await regenerateBusinessProfile();
      queryClient.setQueryData(["business-profile"], updated);
      setEditing(false);
    } catch (e) {
      setError(e instanceof Error ? e.message : d.generateFailed);
    } finally {
      setRegenerating(false);
    }
  }

  const isEdited = profile?.source === "edited";
  const busy = saving || regenerating;

  return (
    <div className="rounded-[8px] border border-ink/[0.07] dark:border-fog/[0.07] bg-white dark:bg-[#1d1636] shadow-sm">
      <div className="flex flex-col gap-3 border-b border-ink/[0.07] dark:border-fog/[0.07] px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-[8px] bg-deep-violet text-white shadow-sm">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" className="h-4.5 w-4.5">
              <path d="M4 19.5A2.5 2.5 0 016.5 17H20" />
              <path d="M6.5 2H20v20H6.5A2.5 2.5 0 014 19.5v-15A2.5 2.5 0 016.5 2z" />
            </svg>
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h2 className="text-[15px] font-bold leading-tight text-foreground">{d.title}</h2>
              {profile && (
                <span
                  title={isEdited ? d.editedTitle : d.autoTitle}
                  className={`inline-flex items-center gap-1 rounded-[8px] px-2 py-0.5 text-[10px] font-bold ${
                    isEdited
                      ? "bg-sky/10 text-sky ring-1 ring-sky/30"
                      : "bg-accent-soft text-deep-violet ring-1 ring-violet-light/30 dark:text-violet-light"
                  }`}
                >
                  {isEdited ? d.editedByYou : d.autoGen}
                </span>
              )}
            </div>
            <p className="text-[11px] font-medium text-foreground/40">
              {d.subtitle}
            </p>
          </div>
        </div>
        {!editing && (
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => void handleRegenerate()}
              disabled={busy}
              title={d.regenTitle}
              className="inline-flex items-center gap-1.5 rounded-[8px] border border-ink/[0.07] dark:border-fog/[0.07] bg-white dark:bg-[#1d1636] px-3 py-2 text-[11px] font-bold text-foreground/60 transition hover:bg-foreground/[0.04] disabled:opacity-50"
            >
              {regenerating ? (
                <>
                  <span className="h-3 w-3 animate-spin rounded-full border-2 border-deep-violet/30 border-t-deep-violet" />
                  {d.reading}
                </>
              ) : (
                <>
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="h-3.5 w-3.5">
                    <path d="M21 12a9 9 0 11-9-9" strokeLinecap="round" />
                    <path d="M9 9l3-3 3 3M9 15l3 3 3-3" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                  {profile ? d.regenerate : d.generate}
                </>
              )}
            </button>
            {profile && (
              <button
                type="button"
                onClick={startEdit}
                disabled={busy}
                className="inline-flex items-center gap-1.5 rounded-[8px] bg-deep-violet px-3.5 py-2 text-[11px] font-bold text-white shadow-sm transition hover:bg-deep-violet/90 disabled:opacity-50"
              >
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" className="h-3.5 w-3.5">
                  <path d="M17 3a2.83 2.83 0 114 4L7.5 20.5 2 22l1.5-5.5z" />
                </svg>
                {d.edit}
              </button>
            )}
          </div>
        )}
      </div>

      {error && (
        <p className="mx-5 mt-3 rounded-[8px] bg-red-50 px-3 py-2 text-[12px] font-medium text-red-600 ring-1 ring-red-200">
          {error}
        </p>
      )}

      {editing ? (
        <div className="space-y-3 px-5 py-4">
          <div>
            <label className="font-sans text-[9px] font-semibold uppercase tracking-[0.16em] text-foreground/40">{d.summary}</label>
            <textarea
              value={form.summary ?? ""}
              onChange={(e) => setForm({ ...form, summary: e.target.value })}
              rows={3}
              placeholder={d.summaryPh}
              className="mt-1 w-full resize-none rounded-[8px] border border-ink/[0.07] dark:border-fog/[0.07] bg-foreground/[0.03] px-3 py-2 text-[12px] font-medium text-foreground placeholder:text-foreground/30 outline-none focus:border-deep-violet/40 focus:bg-white dark:bg-[#1d1636]"
            />
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            {PROFILE_FIELD_META.map((f) => (
              <div key={f.key}>
                <label className="font-sans text-[9px] font-semibold uppercase tracking-[0.16em] text-foreground/40">{profileFieldLabel(f.key, d.fields)}</label>
                {f.textarea ? (
                  <textarea
                    value={form[f.key] ?? ""}
                    onChange={(e) => setForm({ ...form, [f.key]: e.target.value })}
                    rows={2}
                    placeholder={f.placeholder}
                    className="mt-1 w-full resize-none rounded-[8px] border border-ink/[0.07] dark:border-fog/[0.07] bg-foreground/[0.03] px-3 py-2 text-[12px] font-medium text-foreground placeholder:text-foreground/30 outline-none focus:border-deep-violet/40 focus:bg-white dark:bg-[#1d1636]"
                  />
                ) : (
                  <input
                    value={form[f.key] ?? ""}
                    onChange={(e) => setForm({ ...form, [f.key]: e.target.value })}
                    placeholder={f.placeholder}
                    className="mt-1 w-full rounded-[8px] border border-ink/[0.07] dark:border-fog/[0.07] bg-foreground/[0.03] px-3 py-2 text-[12px] font-medium text-foreground placeholder:text-foreground/30 outline-none focus:border-deep-violet/40 focus:bg-white dark:bg-[#1d1636]"
                  />
                )}
              </div>
            ))}
          </div>
          <div className="flex items-center justify-end gap-2 pt-1">
            <button
              type="button"
              onClick={() => setEditing(false)}
              disabled={saving}
              className="rounded-[8px] px-4 py-2 text-[12px] font-semibold text-foreground/50 transition hover:bg-foreground/[0.04] disabled:opacity-50"
            >
              {t.common.cancel}
            </button>
            <button
              type="button"
              onClick={() => void handleSave()}
              disabled={saving}
              className="inline-flex items-center gap-1.5 rounded-[8px] bg-deep-violet px-4 py-2 text-[12px] font-bold text-white shadow-sm transition hover:bg-deep-violet/90 disabled:opacity-50"
            >
              {saving && <span className="h-3 w-3 animate-spin rounded-full border-2 border-white/30 border-t-white" />}
              {d.save}
            </button>
          </div>
        </div>
      ) : loading ? (
        <div className="space-y-2 px-5 py-5">
          <div className="h-4 w-3/4 animate-pulse rounded-[8px] bg-foreground/[0.06]" />
          <div className="h-4 w-1/2 animate-pulse rounded-[8px] bg-foreground/[0.04]" />
        </div>
      ) : profile ? (
        <div className="px-5 py-4">
          {profile.summary ? (
            <p className="text-[13px] leading-relaxed text-foreground/80">{profile.summary}</p>
          ) : (
            <p className="text-[12px] italic text-foreground/35">{d.noSummary}</p>
          )}
          <div className="mt-4 grid gap-3 sm:grid-cols-2">
            {PROFILE_FIELD_META.map((f) => {
              const value = (profile[f.key] as string) ?? "";
              return (
                <div key={f.key} className="rounded-[8px] bg-foreground/[0.03] px-3 py-2.5">
                  <div className="text-[10px] font-bold uppercase tracking-widest text-foreground/35">{profileFieldLabel(f.key, d.fields)}</div>
                  <div className={`mt-0.5 text-[12px] leading-relaxed ${value ? "text-foreground/75" : "italic text-foreground/30"}`}>
                    {value || d.notSet}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      ) : (
        <div className="flex flex-col items-start gap-3 px-5 py-5 sm:flex-row sm:items-center sm:justify-between">
          <p className="max-w-lg text-[12px] leading-relaxed text-foreground/50">
            {d.emptyCard}
          </p>
        </div>
      )}
    </div>
  );
}

function DatabankPageContent() {
  const { t, locale } = useI18n();
  const d = t.dashboard.databank;
  const badgeLabels = d.badge;
  const queryClient = useQueryClient();
  const fmtDate = (iso: string | null | undefined) =>
    iso ? new Date(iso).toLocaleDateString(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US") : "";
  const databanksQuery = useQuery({
    queryKey: ["databanks", "list"] as const,
    queryFn: async () => {
      const data = await listDatabanks();
      return (Array.isArray(data) ? data : data?.databanks ?? []) as Databank[];
    },
  });
  const databanks = databanksQuery.data ?? [];
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const loading = databanksQuery.isPending;
  const docsQuery = useQuery({
    queryKey: ["databanks", "docs", selectedId] as const,
    queryFn: async () => {
      const data = await listDocuments(selectedId!);
      return (Array.isArray(data) ? data : data?.documents ?? []) as DatabankDoc[];
    },
    enabled: !!selectedId,
  });
  const docs = docsQuery.data ?? [];
  const docsLoading = docsQuery.isFetching && !docsQuery.data;
  const [processing, setProcessing] = useState<string | null>(null);
  const [previewDocId, setPreviewDocId] = useState<string | null>(null);
  const [preview, setPreview] = useState<DocumentPreview | null>(null);
  const [previewPage, setPreviewPage] = useState(1);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [q, setQ] = useState("");
  const [filter, setFilter] = useState<string>("all");
  // Add-source bar: files, website pages or pasted text into THIS bank.
  const [sourceMode, setSourceMode] = useState<"files" | "website" | "text" | null>(null);
  const [uploading, setUploading] = useState<string[]>([]);
  const [sourceError, setSourceError] = useState<string | null>(null);
  const crawlerAllowed = useFeatureEnabled("crawler");
  const [crawlUrl, setCrawlUrl] = useState("");
  const [crawlPreviewBusy, setCrawlPreviewBusy] = useState(false);
  const [crawlCandidates, setCrawlCandidates] = useState<{ url: string; title?: string | null }[]>([]);
  const [crawlSelected, setCrawlSelected] = useState<Set<string>>(new Set());
  const [crawlSaving, setCrawlSaving] = useState(false);
  const [pasteName, setPasteName] = useState("");
  const [pasteText, setPasteText] = useState("");

  useEffect(() => {
    if (!selectedId && databanks.length > 0) setSelectedId(databanks[0].id);
  }, [databanks, selectedId]);

  const selected = databanks.find((db) => db.id === selectedId) ?? null;

  function selectBank(id: string | null) {
    setSelectedId(id);
  }

  const crawlQuery = useQuery({
    queryKey: ["databanks", "crawl", selectedId] as const,
    queryFn: async () => {
      const data = await listCrawlSources(selectedId!);
      return (Array.isArray(data?.sources) ? data.sources : []) as CrawlSourceStatus[];
    },
    enabled: !!selectedId,
  });
  const activityQuery = useQuery({
    queryKey: ["databanks", "activity", selectedId] as const,
    queryFn: async () => {
      const data = await fetchActivity(selectedId!);
      return (Array.isArray(data?.events) ? data.events : []) as ActivityEvent[];
    },
    enabled: !!selectedId,
  });
  const crawlSources = crawlQuery.data ?? [];
  const activity = activityQuery.data ?? [];

  // Live progress: poll while documents are processing OR a crawl is queued/
  // running. A fresh one-shot source starts with ZERO documents and status
  // "idle" — gating only on in-flight docs used to freeze the UI at 0/58
  // until a manual refresh, hiding all progress.
  const hasInFlightDocs = docs.some(
    (x) => x.status === "pending" || x.status === "queued" || x.status === "processing",
  );
  const crawlActive = crawlSources.some((s) => {
    const counts = s.page_status_counts ?? {};
    return (
      s.last_status === "idle" ||
      s.last_status === "running" ||
      (counts.discovered ?? 0) > 0
    );
  });
  const hasInFlight = hasInFlightDocs || crawlActive;

  useEffect(() => {
    if (!selectedId || !hasInFlight) return;
    const timer = setInterval(() => {
      void queryClient.invalidateQueries({ queryKey: ["databanks", "docs", selectedId] });
      void queryClient.invalidateQueries({ queryKey: ["databanks", "crawl", selectedId] });
      void queryClient.invalidateQueries({ queryKey: ["databanks", "activity", selectedId] });
    }, 4000);
    return () => clearInterval(timer);
  }, [selectedId, hasInFlight, queryClient]);

  const confirmDeleteDb = confirmDeleteId ? databanks.find((d) => d.id === confirmDeleteId) ?? null : null;

  async function confirmDelete() {
    if (!confirmDeleteId) return;
    const id = confirmDeleteId;
    setDeleting(true);
    try {
      await deleteDatabank(id);
      queryClient.setQueryData<Databank[]>(["databanks", "list"], (prev = []) =>
        prev.filter((db) => db.id !== id),
      );
      if (selectedId === id) {
        const next = databanks.find((d) => d.id !== id)?.id ?? null;
        selectBank(next);
      }
      setConfirmDeleteId(null);
    } catch {}
    finally {
      setDeleting(false);
    }
  }

  async function refreshDocs() {
    if (!selectedId) return;
    await queryClient.invalidateQueries({ queryKey: ["databanks", "docs", selectedId] });
  }

  /** Open the in-bank source bar and bring it into view. */
  function openSourceBar(mode: "files" | "website" | "text") {
    setSourceMode(mode);
    setSourceError(null);
    requestAnimationFrame(() => {
      document
        .getElementById("add-source-bar")
        ?.scrollIntoView({ behavior: "smooth", block: "center" });
    });
  }

  /** Every source we add must move the docs, crawl, activity and bank counts. */
  async function refreshSources() {
    if (!selectedId) return;
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["databanks", "docs", selectedId] }),
      queryClient.invalidateQueries({ queryKey: ["databanks", "crawl", selectedId] }),
      queryClient.invalidateQueries({ queryKey: ["databanks", "activity", selectedId] }),
      queryClient.invalidateQueries({ queryKey: ["databanks", "list"] }),
    ]);
  }

  /** Many files at once, one request each (the API takes one file per call). */
  async function handleUploadFiles(fileList: FileList | null) {
    if (!selectedId || !fileList?.length) return;
    const files = Array.from(fileList);
    setSourceError(null);
    setUploading(files.map((file) => file.name));
    try {
      for (const file of files) await uploadFile(selectedId, file);
      await refreshSources();
    } catch (e) {
      setSourceError(e instanceof Error ? e.message : "Upload failed.");
    } finally {
      setUploading([]);
    }
  }

  async function previewSite() {
    const url = crawlUrl.trim();
    if (!url) return;
    setCrawlPreviewBusy(true);
    setSourceError(null);
    try {
      const data = await previewCrawl(url, "subtree", 100);
      const items = (data?.candidates ?? []) as { url: string; title?: string | null }[];
      setCrawlCandidates(items);
      setCrawlSelected(new Set(items.map((item) => item.url)));
    } catch (e) {
      setSourceError(e instanceof Error ? e.message : "Could not preview this site.");
    } finally {
      setCrawlPreviewBusy(false);
    }
  }

  async function addWebsite() {
    if (!selectedId || crawlSelected.size === 0) return;
    setCrawlSaving(true);
    setSourceError(null);
    try {
      await createCrawlSource(selectedId, {
        url: crawlUrl.trim(),
        scope: "subtree",
        max_pages: crawlSelected.size,
        urls: Array.from(crawlSelected),
        sync_enabled: false,
      });
      await refreshSources();
      setCrawlCandidates([]);
      setCrawlSelected(new Set());
      setCrawlUrl("");
      setSourceMode(null);
    } catch (e) {
      setSourceError(e instanceof Error ? e.message : "Could not add the website.");
    } finally {
      setCrawlSaving(false);
    }
  }

  async function addPastedText() {
    const body = pasteText.trim();
    if (!selectedId || !body) return;
    const base = (pasteName.trim() || "note").replace(/[^\w\- ]+/g, "").slice(0, 60) || "note";
    const file = new File([body], `${base}.txt`, { type: "text/plain" });
    setSourceError(null);
    setUploading([file.name]);
    try {
      await uploadFile(selectedId, file);
      await refreshSources();
      setPasteName("");
      setPasteText("");
      setSourceMode(null);
    } catch (e) {
      setSourceError(e instanceof Error ? e.message : "Could not add the text.");
    } finally {
      setUploading([]);
    }
  }

  async function handleRetryDoc(docId: string) {
    if (!selectedId) return;
    setProcessing(docId);
    try {
      await retryDocuments(selectedId, [docId]);
      setTimeout(() => {
        void refreshDocs().finally(() => setProcessing(null));
      }, 2000);
    } catch {
      setProcessing(null);
    }
  }

  async function handleRetryAll() {
    if (!selectedId) return;
    setProcessing("all");
    try {
      await retryDocuments(selectedId);
      setTimeout(() => {
        void refreshDocs().finally(() => setProcessing(null));
      }, 2000);
    } catch {
      setProcessing(null);
    }
  }

  const filteredDocs = useMemo(() => {
    return docs.filter((d) => {
      const name = (d.filename || d.name || "").toLowerCase();
      const matchesQ = !q || name.includes(q.toLowerCase());
      const matchesFilter = filter === "all" || d.status === filter;
      return matchesQ && matchesFilter;
    });
  }, [docs, q, filter]);

  const stuckCount = docs.filter(
    (d) => d.status === "pending" || d.status === "queued" || d.status === "processing" || d.status === "failed"
  ).length;

  const totalDocs = databanks.reduce((a, b) => a + (b.doc_count ?? 0), 0);
  const totalSize = databanks.reduce((a, b) => a + (b.total_size ?? 0), 0);
  const readyDocs = docs.filter((d) => d.status === "ready" || d.status === "completed" || d.status === "processed").length;

  async function loadPreview(docId: string, page: number) {
    if (!selectedId) return;
    setPreviewLoading(true);
    try {
      const data = await previewDocument(selectedId, docId, page, 25);
      setPreview(data);
      setPreviewDocId(docId);
      setPreviewPage(page);
    } catch {
      setPreview(null);
    } finally {
      setPreviewLoading(false);
    }
  }

  function togglePreview(docId: string) {
    if (previewDocId === docId) {
      setPreviewDocId(null);
      setPreview(null);
    } else {
      void loadPreview(docId, 1);
    }
  }

  return (
    <div className="h-full overflow-y-auto bg-background">
      <div className="space-y-6 p-4 sm:p-6">
        {/* Company Header */}
        <div className="overflow-hidden rounded-[12px] border border-ink/[0.07] bg-white shadow-[0_18px_40px_-32px_rgba(61,29,110,0.45)] dark:border-fog/[0.07] dark:bg-[#1d1636] dark:shadow-none">
        <div className="flex flex-col gap-4 px-4 py-4 sm:flex-row sm:items-center sm:justify-between sm:px-6 sm:py-5">
          <div className="flex min-w-0 items-center gap-3.5">
            <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-[10px] bg-deep-violet text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.2)] dark:bg-violet-soft dark:text-ink">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" className="h-5.5 w-5.5" aria-hidden>
                <ellipse cx="12" cy="5" rx="9" ry="3" />
                <path d="M21 12c0 1.66-4 3-9 3s-9-1.34-9-3" />
                <path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5" />
              </svg>
            </div>
            <div className="min-w-0">
              <h1 className="text-[20px] font-bold leading-none tracking-tight text-ink dark:text-fog sm:text-[22px]">
                {d.title}
              </h1>
              <p className="mt-1 text-[12px] text-ink/65 dark:text-fog/65 sm:text-[13px]">
                {d.subtitle}
              </p>
            </div>
          </div>
          <Link
            href="/dashboard/databank/new"
            className="inline-flex h-9 shrink-0 items-center justify-center gap-1.5 self-start rounded-[8px] bg-deep-violet px-4 text-[12px] font-bold text-white shadow-sm transition hover:bg-deep-violet/90 active:translate-y-px sm:self-auto dark:bg-violet-soft dark:text-ink dark:hover:bg-violet-soft/90"
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" className="h-3.5 w-3.5" aria-hidden>
              <path d="M12 5v14M5 12h14" strokeLinecap="round" />
            </svg>
            {d.new}
          </Link>
        </div>

        {/* The four totals as one hairline ledger, matching the dashboard. */}
        <div className="grid grid-cols-2 gap-px border-t border-ink/[0.06] bg-ink/[0.06] dark:border-fog/[0.06] dark:bg-fog/[0.06] sm:grid-cols-4">
          {[
            { label: d.stats.databanks, value: String(databanks.length) },
            { label: d.stats.documents, value: String(totalDocs) },
            { label: d.stats.storage, value: formatBytes(totalSize) },
            {
              label: d.stats.aiReady,
              value: `${readyDocs}`,
              note: fill(d.stats.inView, { count: docs.length }),
            },
          ].map((stat) => (
            <div key={stat.label} className="bg-white px-4 py-3 dark:bg-[#1d1636]">
              <p className="font-sans text-[9px] font-semibold uppercase tracking-[0.16em] text-ink/65 dark:text-fog/65">
                {stat.label}
              </p>
              <p className="mt-1.5 font-display text-[24px] font-semibold leading-none tracking-[-0.03em] tabular-nums text-ink dark:text-fog">
                {stat.value}
                {stat.note ? (
                  <span className="ms-1.5 font-sans text-[10.5px] font-medium tracking-normal text-ink/65 dark:text-fog/65">
                    {stat.note}
                  </span>
                ) : null}
              </p>
            </div>
          ))}
        </div>

        <div className="flex flex-wrap items-center gap-2 border-t border-ink/[0.06] px-4 py-2.5 text-[11px] font-medium text-ink/65 dark:border-fog/[0.06] dark:text-fog/65 sm:px-6">
          <span className="inline-flex items-center gap-1.5">
            <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" /> {d.live.indexing}
          </span>
          <span className="text-ink/65">•</span>
          <span>{d.live.private}</span>
          <span className="ml-auto hidden items-center gap-1 text-ink/65 sm:inline-flex">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" className="h-3.5 w-3.5" aria-hidden>
              <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />
              <path d="M9 12l2 2 4-4" />
            </svg>
            {d.live.enterprise}
          </span>
        </div>
      </div>

        <IntakeProgressCard />

        {/* Business profile card — AI grounding facts, editable */}
        <BusinessProfileCard />

        {/* Business details — merchant overrides vs Google's official record */}
        <BusinessDetailsSection />

        {/* Databank Grid */}
        <div>
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-[13px] font-bold uppercase tracking-widest text-foreground/40">{d.yourBanks}</h2>
            <span className="text-[11px] font-medium text-foreground/30">{fill(d.total, { count: databanks.length })}</span>
          </div>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4">
            {loading
              ? Array.from({ length: 4 }).map((_, i) => (
                  <div key={i} className="animate-pulse rounded-[8px] border border-ink/[0.07] dark:border-fog/[0.07] bg-white dark:bg-[#1d1636] p-5">
                    <div className="h-10 w-10 rounded-[8px] bg-foreground/[0.06]" />
                    <div className="mt-4 h-4 w-32 rounded-[8px] bg-foreground/[0.06]" />
                    <div className="mt-2 h-3 w-20 rounded-[8px] bg-foreground/[0.04]" />
                  </div>
                ))
              : databanks.map((db) => {
                  const isSelected = selectedId === db.id;
                  return (
                    <div
                      key={db.id}
                      role="button"
                      tabIndex={0}
                      onClick={() => selectBank(isSelected ? null : db.id)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" || e.key === " ") {
                          e.preventDefault();
                          selectBank(isSelected ? null : db.id);
                        }
                      }}
                      className={[
                        "group relative overflow-hidden rounded-[8px] border bg-white dark:bg-[#1d1636] p-5 text-left transition-all",
                        isSelected
                          ? "border-deep-violet shadow-lg shadow-deep-violet/10 ring-1 ring-deep-violet/10"
                          : "border-ink/[0.07] dark:border-fog/[0.07] hover:border-deep-violet/20 hover:shadow-md",
                      ].join(" ")}
                    >
                      {isSelected && <div className="absolute inset-x-0 top-0 h-1 bg-deep-violet" />}
                      <div className="flex items-start justify-between gap-3">
                        <div
                          className="flex h-11 w-11 items-center justify-center rounded-[8px] text-white shadow-sm"
                          style={{ backgroundColor: db.accent_color || "var(--color-deep-violet)" }}
                        >
                          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" className="h-5 w-5">
                            <ellipse cx="12" cy="5" rx="9" ry="3" />
                            <path d="M21 12c0 1.66-4 3-9 3s-9-1.34-9-3" />
                            <path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5" />
                          </svg>
                        </div>
                        <div className="flex items-center gap-1">
                          {isSelected && (
                            <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-deep-violet text-white">
                              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" className="h-3 w-3">
                                <path d="M5 12l7 7 7-7" strokeLinecap="round" strokeLinejoin="round" />
                              </svg>
                            </span>
                          )}
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              setConfirmDeleteId(db.id);
                            }}
                            className="rounded-[8px] p-1.5 text-foreground/20 opacity-0 transition hover:bg-red-500/10 hover:text-red-600 group-hover:opacity-100"
                            title={d.deleteAria}
                          >
                            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" className="h-3.5 w-3.5">
                              <path d="M3 6h18M8 6V4a2 2 0 012-2h4a2 2 0 012 2v2M19 6v14a2 2 0 01-2 2H7a2 2 0 01-2-2V6M10 11v6M14 11v6" />
                            </svg>
                          </button>
                        </div>
                      </div>
                      <div className="mt-4 text-[15px] font-bold leading-tight text-foreground">{db.name}</div>
                      <div className="mt-1 line-clamp-2 text-[12px] leading-relaxed text-foreground/50">
                        {db.description || d.noDesc}
                      </div>
                      <div className="mt-4 flex items-center gap-2">
                        <span className="inline-flex items-center gap-1 rounded-[8px] bg-foreground/[0.06] px-2.5 py-1 text-[11px] font-semibold text-foreground/60">
                          <span className="h-1.5 w-1.5 rounded-full bg-deep-violet" />
                          {fill(d.docs, { count: db.doc_count ?? 0 })}
                        </span>
                        <span className="text-[11px] font-medium text-foreground/30">{formatBytes(db.total_size ?? 0)}</span>
                        {isSelected && <span className="ml-auto text-[11px] font-bold text-deep-violet">{d.selected}</span>}
                      </div>
                    </div>
                  );
                })}
          </div>
        </div>

        {!loading && databanks.length === 0 && (
          <div className="flex flex-col items-center justify-center rounded-[8px] border border-dashed border-deep-violet/25 bg-white dark:bg-[#1d1636] px-6 py-16 text-center shadow-sm">
            <div className="flex h-16 w-16 items-center justify-center rounded-[8px] bg-deep-violet text-white shadow-lg shadow-deep-violet/20">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" className="h-8 w-8">
                <ellipse cx="12" cy="5" rx="9" ry="3" />
                <path d="M21 12c0 1.66-4 3-9 3s-9-1.34-9-3" />
                <path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5" />
              </svg>
            </div>
            <h2 className="mt-5 text-[18px] font-bold tracking-tight text-foreground">{d.emptyTitle}</h2>
            <p className="mt-2 max-w-md text-[13px] leading-relaxed text-foreground/50">
              {d.emptyDesc}
            </p>
            <Link
              href="/dashboard/databank/new"
              className="mt-6 inline-flex items-center gap-1.5 rounded-[8px] bg-deep-violet px-6 py-2.5 text-[13px] font-bold text-white shadow-md shadow-deep-violet/20 transition hover:bg-deep-violet/90 active:scale-[0.98]"
            >
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" className="h-4 w-4">
                <path d="M12 5v14M5 12h14" strokeLinecap="round" />
              </svg>
              {d.createFirst}
            </Link>
          </div>
        )}

        {/* Selected databank detail */}
        {selected && (
          <div className="overflow-hidden rounded-[8px] border border-ink/[0.07] dark:border-fog/[0.07] bg-white dark:bg-[#1d1636] shadow-sm">
            <div className="flex flex-col gap-3 border-b border-ink/[0.07] dark:border-fog/[0.07] bg-foreground/[0.02] px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
              <div className="flex items-center gap-3">
                <div
                  className="flex h-10 w-10 items-center justify-center rounded-[8px] text-white shadow-sm"
                  style={{ backgroundColor: selected.accent_color || "var(--color-deep-violet)" }}
                >
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" className="h-5 w-5">
                    <ellipse cx="12" cy="5" rx="9" ry="3" />
                    <path d="M21 12c0 1.66-4 3-9 3s-9-1.34-9-3" />
                    <path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5" />
                  </svg>
                </div>
                <div>
                  <h2 className="text-[16px] font-bold leading-tight text-foreground">{selected.name}</h2>
                  {selected.description && <p className="text-[12px] text-foreground/50">{selected.description}</p>}
                </div>
              </div>
              <div className="flex items-center gap-2">
                <span className="hidden items-center gap-1.5 rounded-[8px] bg-emerald/10 px-3 py-1 text-[11px] font-bold text-emerald ring-1 ring-emerald/30 sm:inline-flex">
                  <span className="h-1.5 w-1.5 rounded-full bg-emerald" /> {d.detail.live}
                </span>
                <button
                  type="button"
                  onClick={() => openSourceBar("files")}
                  className="inline-flex items-center gap-1.5 rounded-[8px] bg-deep-violet px-3.5 py-2 text-[12px] font-bold text-white shadow-sm transition hover:bg-deep-violet/90"
                >
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="h-3.5 w-3.5">
                    <path d="M12 5v14M5 12h14" strokeLinecap="round" />
                  </svg>
                  {d.detail.addSource}
                </button>
              </div>
            </div>

            {/* Add sources into THIS bank: files, website pages, pasted text */}
            <div id="add-source-bar" className="border-b border-ink/[0.07] px-4 py-3 dark:border-fog/[0.07] sm:px-5">
              <div className="flex flex-wrap items-center gap-1.5">
                {([
                  ["files", d.detail.sourceFiles],
                  ...(crawlerAllowed === false
                    ? []
                    : ([["website", d.detail.sourceWebsite]] as const)),
                  ["text", d.detail.sourceText],
                ] as const).map(([mode, label]) => (
                  <button
                    key={mode}
                    type="button"
                    aria-pressed={sourceMode === mode}
                    onClick={() => {
                      setSourceMode(sourceMode === mode ? null : mode);
                      setSourceError(null);
                    }}
                    className={`rounded-[6px] px-2.5 py-1.5 text-[11px] font-bold transition ${
                      sourceMode === mode
                        ? "bg-deep-violet text-white"
                        : "bg-ink/[0.04] text-ink/65 hover:bg-ink/[0.07] dark:bg-fog/[0.06] dark:text-fog/65 dark:hover:bg-fog/[0.1]"
                    }`}
                  >
                    + {label}
                  </button>
                ))}
                {uploading.length > 0 && (
                  <span className="text-[11px] font-semibold text-deep-violet dark:text-violet-light">
                    {d.detail.sourceUploading} {uploading.length}
                  </span>
                )}
              </div>

              {sourceMode === "files" && (
                <label className="mt-2 flex cursor-pointer flex-col items-center rounded-[8px] border border-dashed border-deep-violet/25 px-3 py-4 text-center transition hover:bg-deep-violet/[0.02]">
                  <span className="text-[11.5px] font-semibold text-ink/60 dark:text-fog/60">
                    {d.detail.sourceFilesHint}
                  </span>
                  <input
                    type="file"
                    multiple
                    accept=".pdf,.docx,.txt,.md,.csv,.xlsx"
                    className="hidden"
                    onChange={(e) => void handleUploadFiles(e.target.files)}
                  />
                </label>
              )}

              {crawlerAllowed === false && (
                <PlanRequiredCard feature="crawler" compact className="mt-2" />
              )}

              {sourceMode === "website" && crawlerAllowed !== false && (
                <div className="mt-2 space-y-2">
                  <div className="flex flex-col gap-2 sm:flex-row">
                    <input
                      value={crawlUrl}
                      onChange={(e) => setCrawlUrl(e.target.value)}
                      placeholder="https://example.com"
                      aria-label={d.detail.sourceWebsite}
                      className="min-w-0 flex-1 rounded-[8px] border border-ink/[0.08] bg-white px-3 py-2 text-[12px] text-ink outline-none transition focus:border-deep-violet/30 dark:border-fog/[0.08] dark:bg-[#1d1636] dark:text-fog"
                    />
                    <button
                      type="button"
                      onClick={() => void previewSite()}
                      disabled={crawlPreviewBusy || !crawlUrl.trim()}
                      className="rounded-[8px] border border-ink/[0.08] px-3 py-2 text-[11.5px] font-semibold text-ink/60 transition hover:bg-ink/[0.03] disabled:opacity-40 dark:border-fog/[0.08] dark:text-fog/60 dark:hover:bg-fog/[0.05]"
                    >
                      {crawlPreviewBusy ? "…" : d.detail.sourcePreview}
                    </button>
                  </div>
                  <p className="text-[10.5px] text-ink/65 dark:text-fog/65">{d.detail.sourceWebsiteHint}</p>
                  {crawlCandidates.length > 0 && (
                    <>
                      <div className="max-h-44 overflow-y-auto rounded-[8px] border border-ink/[0.06] bg-white p-1.5 dark:border-fog/[0.07] dark:bg-[#1d1636]">
                        {crawlCandidates.map((candidate) => (
                          <label
                            key={candidate.url}
                            className="flex cursor-pointer items-center gap-2 rounded-[6px] px-2 py-1.5 text-[11.5px] transition hover:bg-ink/[0.03] dark:hover:bg-fog/[0.05]"
                          >
                            <input
                              type="checkbox"
                              checked={crawlSelected.has(candidate.url)}
                              onChange={() =>
                                setCrawlSelected((prev) => {
                                  const next = new Set(prev);
                                  if (next.has(candidate.url)) next.delete(candidate.url);
                                  else next.add(candidate.url);
                                  return next;
                                })
                              }
                              className="h-3.5 w-3.5 accent-[#3D1D6E]"
                            />
                            <span className="min-w-0 flex-1 truncate text-ink/70 dark:text-fog/70" title={candidate.url}>
                              {candidate.url}
                            </span>
                          </label>
                        ))}
                      </div>
                      <button
                        type="button"
                        onClick={() => void addWebsite()}
                        disabled={crawlSaving || crawlSelected.size === 0}
                        className="rounded-[8px] bg-deep-violet px-3 py-2 text-[11.5px] font-bold text-white transition hover:bg-deep-violet/90 disabled:opacity-40"
                      >
                        {d.detail.sourceAddPages.replace("{count}", String(crawlSelected.size))}
                      </button>
                    </>
                  )}
                </div>
              )}

              {sourceMode === "text" && (
                <div className="mt-2 space-y-2">
                  <input
                    value={pasteName}
                    onChange={(e) => setPasteName(e.target.value)}
                    placeholder={d.detail.sourceTextName}
                    aria-label={d.detail.sourceTextName}
                    className="w-full rounded-[8px] border border-ink/[0.08] bg-white px-3 py-2 text-[12px] text-ink outline-none transition focus:border-deep-violet/30 dark:border-fog/[0.08] dark:bg-[#1d1636] dark:text-fog"
                  />
                  <textarea
                    value={pasteText}
                    onChange={(e) => setPasteText(e.target.value)}
                    rows={4}
                    placeholder={d.detail.sourceTextBody}
                    aria-label={d.detail.sourceTextBody}
                    className="w-full resize-y rounded-[8px] border border-ink/[0.08] bg-white px-3 py-2 text-[12px] text-ink outline-none transition focus:border-deep-violet/30 dark:border-fog/[0.08] dark:bg-[#1d1636] dark:text-fog"
                  />
                  <button
                    type="button"
                    onClick={() => void addPastedText()}
                    disabled={!pasteText.trim() || uploading.length > 0}
                    className="rounded-[8px] bg-deep-violet px-3 py-2 text-[11.5px] font-bold text-white transition hover:bg-deep-violet/90 disabled:opacity-40"
                  >
                    {d.detail.sourceTextAdd}
                  </button>
                </div>
              )}

              {sourceError && (
                <p role="alert" className="mt-2 text-[11px] font-semibold text-red-600">
                  {sourceError}
                </p>
              )}
            </div>

            {/* Crawler sources (live page-level progress) */}
            {crawlSources.length > 0 && (
              <div className="space-y-2 border-b border-ink/[0.07] dark:border-fog/[0.07] bg-foreground/[0.015] px-5 py-4">
                {crawlSources.map((s) => {
                  const counts = s.page_status_counts ?? {};
                  const crawled = (counts.crawled ?? 0) + (counts.unchanged ?? 0);
                  const failed = counts.failed ?? 0;
                  const discovered = counts.discovered ?? 0;
                  const total = s.page_count || crawled + failed + discovered;
                  const pct = total > 0 ? Math.round((crawled / total) * 100) : 0;
                  const busy = s.last_status === "running";
                  return (
                    <div key={s.id} className="rounded-[8px] border border-ink/[0.07] dark:border-fog/[0.07] bg-white dark:bg-[#1d1636] px-3.5 py-3">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex min-w-0 items-center gap-2">
                          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" className="h-4 w-4 shrink-0 text-deep-violet">
                            <circle cx="12" cy="12" r="9" />
                            <path d="M3 12h18M12 3a15 15 0 010 18M12 3a15 15 0 000 18" />
                          </svg>
                          <span className="truncate text-[12px] font-bold text-foreground">{s.start_url}</span>
                          {s.sync_enabled && (
                            <span className="rounded-[8px] bg-emerald/10 px-2 py-0.5 text-[10px] font-bold text-emerald ring-1 ring-emerald/30">
                              {fill(d.crawler.autoSync, { n: s.sync_interval_minutes })}
                            </span>
                          )}
                        </div>
                        <div className="flex items-center gap-2 text-[11px] font-semibold">
                          {busy ? (
                            <span className="inline-flex items-center gap-1.5 rounded-[8px] bg-deep-violet/10 px-2 py-0.5 text-deep-violet">
                              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-deep-violet" />
                              {d.crawler.crawling}
                            </span>
                          ) : s.last_status === "success" ? (
                            <span className="rounded-[8px] bg-emerald/10 px-2 py-0.5 text-emerald">{d.crawler.done}</span>
                          ) : s.last_status === "failed" ? (
                            <span className="rounded-[8px] bg-red-50 px-2 py-0.5 text-red-600">{d.crawler.failed}</span>
                          ) : s.last_status === "idle" && discovered > 0 ? (
                            <span className="inline-flex items-center gap-1.5 rounded-[8px] bg-deep-violet/10 px-2 py-0.5 text-deep-violet">
                              <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-deep-violet" />
                              {d.crawler.queued}
                            </span>
                          ) : (
                            <span className="rounded-[8px] bg-foreground/[0.06] px-2 py-0.5 text-foreground/50">
                              {s.last_status === "running" ? d.crawler.running : d.crawler.idle}
                            </span>
                          )}
                        </div>
                      </div>
                      <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-foreground/[0.08]">
                        <div
                          className="h-full rounded-full bg-deep-violet transition-all duration-500"
                          style={{ width: `${pct}%` }}
                        />
                      </div>
                      <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-foreground/50">
                        <span>{fill(d.crawler.pagesCrawled, { done: crawled, total })}</span>
                        {discovered > 0 && <span>· {fill(d.crawler.queuedCount, { n: discovered })}</span>}
                        {failed > 0 && <span className="text-red-600">· {fill(d.crawler.failedCount, { n: failed })}</span>}
                        {s.error && <span className="truncate text-red-600">· {s.error}</span>}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}

            {/* Activity (organized log: ingest, crawls, failures) */}
            {activity.length > 0 && (
              <div className="border-b border-ink/[0.07] dark:border-fog/[0.07] bg-foreground/[0.015] px-5 py-4">
                <div className="mb-3 flex items-center gap-2">
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" className="h-4 w-4 text-foreground/40">
                    <path d="M6 8a6 6 0 0112 0c0 7 3 9 3 9H3s3-2 3-9M10.3 21a1.94 1.94 0 003.4 0" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                  <span className="font-sans text-[9px] font-semibold uppercase tracking-[0.16em] text-foreground/40">{d.activity.title}</span>
                </div>
                <div className="max-h-56 space-y-1.5 overflow-y-auto pr-1">
                  {activity.map((ev, i) => {
                    const isError = ev.type === "error" || ev.status === "failed";
                    const isDone = ev.status === "done" || ev.status === "success" || ev.status === "completed";
                    const isRunning = ev.status === "running" || ev.status === "queued";
                    const dot = isError ? "bg-red-500" : isDone ? "bg-emerald" : isRunning ? "bg-deep-violet animate-pulse" : "bg-foreground/25";
                    const label =
                      ev.type === "crawl" ? d.activity.crawl :
                      ev.type === "ingest" ? d.activity.ingest :
                      d.activity.error;
                    return (
                      <div key={`${ev.type}-${ev.at ?? i}-${i}`} className="flex items-start gap-2.5 rounded-[8px] bg-white dark:bg-[#1d1636] px-3 py-2 ring-1 ring-card-border">
                        <span className={`mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full ${dot}`} />
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-2">
                            <span className="rounded-[8px] bg-foreground/[0.05] px-1.5 py-0.5 text-[9px] font-bold uppercase tracking-wide text-foreground/45">{label}</span>
                            <span className="truncate text-[12px] font-semibold text-foreground/85">{ev.title}</span>
                          </div>
                          {ev.detail && (
                            <div className={`mt-0.5 truncate text-[11px] ${isError ? "text-red-600" : "text-foreground/45"}`}>{ev.detail}</div>
                          )}
                        </div>
                        {ev.at && (
                          <span className="shrink-0 text-[10px] tabular-nums text-foreground/30">
                            {new Date(ev.at).toLocaleTimeString(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US", { hour: "2-digit", minute: "2-digit" })}
                          </span>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>
            )}

            {/* Stats */}
            <div className="grid grid-cols-3 divide-x divide-card-border border-b border-ink/[0.07] dark:border-fog/[0.07] bg-foreground/[0.015]">
              <div className="px-5 py-4">
                <div className="flex items-center gap-1.5 font-sans text-[9px] font-semibold uppercase tracking-[0.16em] text-foreground/40">
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" className="h-3 w-3">
                    <path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8z" />
                    <path d="M14 2v6h6" />
                  </svg>
                  {d.detail.documents}
                </div>
                <div className="mt-1 font-display text-[26px] font-semibold leading-none tracking-[-0.03em] tabular-nums text-foreground">{selected.doc_count ?? docs.length}</div>
              </div>
              <div className="px-5 py-4">
                <div className="flex items-center gap-1.5 font-sans text-[9px] font-semibold uppercase tracking-[0.16em] text-foreground/40">
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" className="h-3 w-3">
                    <path d="M21 12c0 1.66-4 3-9 3s-9-1.34-9-3" />
                    <path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5" />
                  </svg>
                  {d.detail.storage}
                </div>
                <div className="mt-1 font-display text-[26px] font-semibold leading-none tracking-[-0.03em] tabular-nums text-foreground">{formatBytes(selected.total_size ?? 0)}</div>
              </div>
              <div className="px-5 py-4">
                <div className="flex items-center gap-1.5 font-sans text-[9px] font-semibold uppercase tracking-[0.16em] text-foreground/40">
                  <span className="h-2 w-2 rounded-full bg-emerald" /> {d.detail.aiSearch}
                </div>
                <div className="mt-1 text-[13px] font-bold">
                  {docs.some((x) => x.status === "completed" || x.status === "ready") ? (
                    <span className="text-emerald">{d.detail.active}</span>
                  ) : docsLoading ? (
                    <span className="text-foreground/40">{d.detail.checking}</span>
                  ) : (
                    <span className="text-foreground/40">{d.detail.noData}</span>
                  )}
                </div>
              </div>
            </div>

            {/* Toolbar */}
            <div className="flex flex-col gap-3 border-b border-ink/[0.07] dark:border-fog/[0.07] bg-white dark:bg-[#1d1636] px-4 py-3 sm:flex-row sm:items-center sm:justify-between">
              <div className="flex flex-1 items-center gap-2">
                <div className="relative flex-1 sm:max-w-xs">
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-foreground/30">
                    <circle cx="11" cy="11" r="7" />
                    <path d="M20 20l-3.5-3.5" strokeLinecap="round" />
                  </svg>
                  <input
                    value={q}
                    onChange={(e) => setQ(e.target.value)}
                    placeholder={d.detail.searchPh}
                    className="w-full rounded-[8px] border border-ink/[0.07] dark:border-fog/[0.07] bg-foreground/[0.03] py-2 pl-8 pr-3 text-[12px] font-medium text-foreground placeholder:text-foreground/30 outline-none transition focus:border-deep-violet/30 focus:bg-white dark:bg-[#1d1636]"
                  />
                </div>
                <select
                  value={filter}
                  onChange={(e) => setFilter(e.target.value)}
                  className="rounded-[8px] border border-ink/[0.07] dark:border-fog/[0.07] bg-white dark:bg-[#1d1636] px-2.5 py-2 text-[12px] font-semibold text-foreground/60 outline-none focus:border-deep-violet/30"
                >
                  <option value="all">{d.detail.statuses.all}</option>
                  <option value="ready">{d.detail.statuses.ready}</option>
                  <option value="processing">{d.detail.statuses.processing}</option>
                  <option value="pending">{d.detail.statuses.pending}</option>
                  <option value="failed">{d.detail.statuses.failed}</option>
                </select>
              </div>
              <div className="flex items-center gap-2">
                <span className="hidden text-[11px] font-medium text-foreground/40 sm:block">
                  {fill(d.detail.of, { a: filteredDocs.length, b: docs.length })}
                </span>
                {stuckCount > 0 && (
                  <button
                    type="button"
                    onClick={() => void handleRetryAll()}
                    disabled={processing === "all"}
                    className="inline-flex items-center gap-1.5 rounded-[8px] bg-deep-violet px-3.5 py-2 text-[11px] font-bold text-white shadow-sm transition hover:bg-deep-violet/90 disabled:opacity-50"
                  >
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="h-3 w-3">
                      <path d="M21 12a9 9 0 11-9-9" strokeLinecap="round" />
                      <path d="M9 9l3-3 3 3M9 15l3 3 3-3" strokeLinecap="round" strokeLinejoin="round" />
                    </svg>
                    {processing === "all" ? d.detail.retrying : fill(d.detail.retry, { count: stuckCount })}
                  </button>
                )}
              </div>
            </div>

            {/* Table */}
            {docsLoading ? (
              <div className="space-y-2 p-4">
                {Array.from({ length: 3 }).map((_, i) => (
                  <div key={i} className="h-14 animate-pulse rounded-[8px] bg-foreground/[0.04]" />
                ))}
              </div>
            ) : filteredDocs.length === 0 ? (
              <div className="flex flex-col items-center px-6 py-12 text-center">
                <div className="flex h-12 w-12 items-center justify-center rounded-[8px] bg-foreground/[0.04] text-foreground/20">
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" className="h-6 w-6">
                    <path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8z" strokeLinecap="round" strokeLinejoin="round" />
                    <path d="M14 2v6h6" />
                  </svg>
                </div>
                <p className="mt-3 text-[13px] font-semibold text-foreground/60">
                  {q || filter !== "all" ? d.detail.noMatch : d.detail.noDocs}
                </p>
                <p className="mt-1 max-w-sm text-[12px] leading-relaxed text-foreground/35">
                  {q || filter !== "all" ? d.detail.trySearch : d.detail.uploadCsv}
                </p>
                {!q && filter === "all" && (
                  <button
                    type="button"
                    onClick={() => openSourceBar("files")}
                    className="mt-4 inline-flex items-center gap-1.5 rounded-[8px] bg-accent-soft px-4 py-2 text-[12px] font-bold text-deep-violet transition hover:bg-deep-violet/15 dark:text-violet-light"
                  >
                    {d.detail.addFirst}
                  </button>
                )}
              </div>
            ) : (
              <div className="overflow-hidden">
                <div className="overflow-x-auto">
                  <table className="w-full">
                    <thead>
                      <tr className="border-b border-ink/[0.07] dark:border-fog/[0.07] bg-foreground/[0.02] text-left">
                        <th className="px-4 py-2.5 font-sans text-[9px] font-semibold uppercase tracking-[0.16em] text-foreground/40">{d.detail.file}</th>
                        <th className="hidden px-3 py-2.5 font-sans text-[9px] font-semibold uppercase tracking-[0.16em] text-foreground/40 sm:table-cell">{d.detail.type}</th>
                        <th className="px-3 py-2.5 font-sans text-[9px] font-semibold uppercase tracking-[0.16em] text-foreground/40">{d.detail.size}</th>
                        <th className="px-3 py-2.5 font-sans text-[9px] font-semibold uppercase tracking-[0.16em] text-foreground/40">{d.detail.status}</th>
                        <th className="px-4 py-2.5 text-right font-sans text-[9px] font-semibold uppercase tracking-[0.16em] text-foreground/40">{d.detail.actions}</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-card-border">
                      {filteredDocs.map((doc) => (
                        <Fragment key={doc.id}>
                          <tr className="group transition hover:bg-foreground/[0.015]">
                            <td className="px-4 py-3">
                              <div className="flex items-center gap-3">
                                <FileIcon type={doc.file_type} />
                                <div className="min-w-0">
                                  <div className="flex min-w-0 items-center gap-2">
                                    <span className="truncate text-[12px] font-semibold text-foreground">{doc.filename || doc.name || doc.id}</span>
                                    {doc.lang && (
                                      <span
                                        className="shrink-0 rounded-[8px] bg-deep-violet/10 px-1.5 py-0.5 text-[9px] font-bold uppercase tracking-wide text-deep-violet"
                                        title={doc.variant_group ? `Language variant of ${doc.variant_group}` : doc.lang}
                                      >
                                        {doc.lang}
                                      </span>
                                    )}
                                    {doc.intent && (
                                      <span className="shrink-0 rounded-[8px] bg-foreground/[0.06] px-1.5 py-0.5 text-[9px] font-bold uppercase tracking-wide text-foreground/45">
                                        {doc.intent}
                                      </span>
                                    )}
                                  </div>
                                  {(doc.ai_summary || doc.summary) && (
                                    <div
                                      className="mt-0.5 line-clamp-1 text-[11px] leading-snug text-foreground/40"
                                      title={doc.ai_summary || doc.summary || undefined}
                                    >
                                      {doc.ai_summary || doc.summary}
                                    </div>
                                  )}
                                  {!doc.summary && (
                                    <div className="text-[11px] text-foreground/35 sm:hidden">{doc.file_type || "—"} · {formatBytes(doc.file_size ?? 0)}</div>
                                  )}
                                </div>
                              </div>
                            </td>
                            <td className="hidden px-3 py-3 sm:table-cell">
                              <span className="inline-flex rounded-[8px] bg-foreground/[0.06] px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-foreground/50">
                                {doc.file_type || "—"}
                              </span>
                            </td>
                            <td className="px-3 py-3 text-[12px] font-medium tabular-nums text-foreground/50">{formatBytes(doc.file_size ?? 0)}</td>
                            <td className="px-3 py-3">
                              <StatusBadge status={doc.status} labels={badgeLabels} />
                            </td>
                            <td className="px-4 py-3">
                              <div className="flex items-center justify-end gap-1">
                                <button
                                  type="button"
                                  onClick={() => togglePreview(doc.id)}
                                  className={`rounded-[8px] px-2.5 py-1 text-[11px] font-semibold transition ${previewDocId === doc.id ? "bg-foreground text-background" : "border border-ink/[0.07] dark:border-fog/[0.07] bg-white dark:bg-[#1d1636] text-foreground/60 hover:bg-foreground/[0.04]"}`}
                                >
                                  {previewDocId === doc.id ? d.detail.hide : d.detail.view}
                                </button>
                                {(doc.status === "pending" || doc.status === "queued" || doc.status === "processing" || doc.status === "failed") && (
                                  <button
                                    type="button"
                                    onClick={() => void handleRetryDoc(doc.id)}
                                    disabled={processing === doc.id}
                                    className="rounded-[8px] bg-accent-soft px-2.5 py-1 text-[11px] font-bold text-deep-violet transition hover:bg-deep-violet/15 disabled:opacity-50 dark:text-violet-light"
                                  >
                                    {processing === doc.id ? "…" : d.detail.retryShort}
                                  </button>
                                )}
                              </div>
                            </td>
                          </tr>
                          {previewDocId === doc.id && (
                            <tr className="bg-foreground/[0.015]">
                              <td colSpan={5} className="px-4 py-4">
                                {previewLoading ? (
                                  <div className="space-y-2">
                                    {Array.from({ length: 3 }).map((_, i) => (
                                      <div key={i} className="h-10 animate-pulse rounded-[8px] bg-foreground/[0.05]" />
                                    ))}
                                  </div>
                                ) : !preview ? (
                                  <p className="py-2 text-center text-[12px] text-foreground/40">{d.detail.previewFail}</p>
                                ) : preview.kind === "table" ? (
                                  <div className="overflow-hidden rounded-[8px] border border-ink/[0.07] dark:border-fog/[0.07] bg-white dark:bg-[#1d1636] shadow-sm">
                                    <div className="flex items-center justify-between border-b border-ink/[0.07] dark:border-fog/[0.07] bg-foreground/[0.02] px-3 py-2">
                                      <span className="text-[11px] font-bold text-foreground/60">
                                        {fill(d.detail.rowsCols, { rows: preview.total, cols: preview.columns?.length ?? 0 })}
                                      </span>
                                      <span className="text-[11px] font-medium text-foreground/30">{fill(d.detail.page, { page: previewPage })}</span>
                                    </div>
                                    <div className="overflow-x-auto">
                                      <table className="w-full text-[12px]">
                                        <thead>
                                          <tr className="border-b border-ink/[0.07] dark:border-fog/[0.07] bg-foreground/[0.03]">
                                            {(preview.columns ?? []).map((col) => (
                                              <th key={col} className="whitespace-nowrap px-3 py-2 text-left text-[11px] font-bold text-foreground/60">
                                                {col}
                                              </th>
                                            ))}
                                          </tr>
                                        </thead>
                                        <tbody>
                                          {(preview.rows ?? []).map((row, ri) => (
                                            <tr key={ri} className="border-b border-foreground/[0.04] last:border-0 hover:bg-foreground/[0.015]">
                                              {(preview.columns ?? []).map((col) => (
                                                <td key={col} className="max-w-[200px] truncate px-3 py-2 text-foreground/70">
                                                  {row[col] ?? ""}
                                                </td>
                                              ))}
                                            </tr>
                                          ))}
                                        </tbody>
                                      </table>
                                    </div>
                                    {preview.total > preview.page_size && (
                                      <div className="flex items-center justify-between border-t border-ink/[0.07] dark:border-fog/[0.07] bg-foreground/[0.015] px-3 py-2">
                                        <button
                                          type="button"
                                          disabled={previewPage <= 1 || previewLoading}
                                          onClick={() => void loadPreview(doc.id, previewPage - 1)}
                                          className="rounded-[8px] border border-ink/[0.07] dark:border-fog/[0.07] bg-white dark:bg-[#1d1636] px-3 py-1.5 text-[11px] font-semibold text-foreground/60 transition hover:bg-foreground/[0.03] disabled:opacity-30"
                                        >
                                          {d.detail.prev}
                                        </button>
                                        <span className="text-[11px] font-medium text-foreground/40">
                                          {fill(d.detail.pageOf, { page: previewPage, total: Math.ceil(preview.total / preview.page_size) })}
                                        </span>
                                        <button
                                          type="button"
                                          disabled={previewPage >= Math.ceil(preview.total / preview.page_size) || previewLoading}
                                          onClick={() => void loadPreview(doc.id, previewPage + 1)}
                                          className="rounded-[8px] border border-ink/[0.07] dark:border-fog/[0.07] bg-white dark:bg-[#1d1636] px-3 py-1.5 text-[11px] font-semibold text-foreground/60 transition hover:bg-foreground/[0.03] disabled:opacity-30"
                                        >
                                          {d.detail.next}
                                        </button>
                                      </div>
                                    )}
                                  </div>
                                ) : (
                                  <div className="rounded-[8px] border border-ink/[0.07] dark:border-fog/[0.07] bg-white dark:bg-[#1d1636] p-4 shadow-sm">
                                    <p className="mb-3 text-[11px] font-bold uppercase tracking-wide text-foreground/40">
                                      {fill(d.detail.chunks, { count: preview.total })}
                                    </p>
                                    <div className="space-y-2">
                                      {(preview.chunks ?? []).map((c, i) => (
                                        <p key={i} className="rounded-[8px] bg-foreground/[0.03] px-3 py-2.5 text-[12px] leading-relaxed text-foreground/65">
                                          {c}
                                        </p>
                                      ))}
                                      {(preview.chunks ?? []).length === 0 && (
                                        <p className="py-2 text-center text-[12px] text-foreground/40">{d.detail.noChunks}</p>
                                      )}
                                    </div>
                                  </div>
                                )}
                              </td>
                            </tr>
                          )}
                        </Fragment>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </div>
        )}
      </div>

      {/* Delete confirmation — destructive */}
      {confirmDeleteId && (
        <div
          role="alertdialog"
          aria-modal="true"
          aria-label={d.deleteModal.aria}
          className="fixed inset-0 z-50 flex items-center justify-center bg-foreground/40 p-4"
          onClick={() => !deleting && setConfirmDeleteId(null)}
        >
          <div
            className="w-full max-w-md rounded-[8px] border border-ink/[0.07] dark:border-fog/[0.07] bg-white dark:bg-[#1d1636] p-5 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex h-10 w-10 items-center justify-center rounded-[8px] bg-red-50 text-red-600">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" className="h-5 w-5">
                <path d="M12 9v6M12 17h.01M10.3 3.3l-7 12A2 2 0 005 18h14a2 2 0 001.7-3l-7-12a2 2 0 00-3.4 0z" />
              </svg>
            </div>
            <h2 className="mt-3 text-[15px] font-bold text-foreground">
              {fill(d.deleteModal.title, { name: confirmDeleteDb?.name ?? "databank" })}
            </h2>
            <p className="mt-2 text-[13px] leading-relaxed text-foreground/60">
              {d.deleteModal.desc}
            </p>
            {confirmDeleteDb && (confirmDeleteDb.doc_count ?? 0) > 0 && (
              <p className="mt-2 rounded-[8px] bg-amber/10 px-3 py-2 text-[11px] font-medium text-amber ring-1 ring-amber/30">
                {(confirmDeleteDb.doc_count ?? 0) === 1
                  ? fill(d.deleteModal.lostOne, { count: confirmDeleteDb.doc_count ?? 0, size: formatBytes(confirmDeleteDb.total_size ?? 0) })
                  : fill(d.deleteModal.lostMany, { count: confirmDeleteDb.doc_count ?? 0, size: formatBytes(confirmDeleteDb.total_size ?? 0) })}
              </p>
            )}
            <div className="mt-5 flex justify-end gap-2">
              <button
                onClick={() => setConfirmDeleteId(null)}
                disabled={deleting}
                className="rounded-[8px] px-4 py-2 text-[12px] font-semibold text-foreground/60 transition hover:bg-foreground/[0.04] disabled:opacity-50"
              >
                {t.common.cancel}
              </button>
              <button
                onClick={() => void confirmDelete()}
                disabled={deleting}
                className="inline-flex items-center gap-1.5 rounded-[8px] bg-red-500 px-4 py-2 text-[12px] font-bold text-white shadow-sm transition hover:bg-red-600 disabled:opacity-50"
              >
                {deleting ? (
                  <>
                    <span className="h-3 w-3 animate-spin rounded-full border-2 border-white/30 border-t-white" />
                    {d.deleteModal.deleting}
                  </>
                ) : (
                  d.deleteModal.delete
                )}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

export default function DatabankPage() {
  // Plan-gated by this route's layout.tsx — the page never mounts without it.
  return <DatabankPageContent />;
}
