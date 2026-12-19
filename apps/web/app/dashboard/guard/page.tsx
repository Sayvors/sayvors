"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { apiFetch } from "@/lib/api-rag";
import { useI18n } from "@/lib/i18n/I18nProvider";

interface GuardLocation {
  channel_id: string;
  location_id: string;
  name: string;
  status: string;
  monitor_enabled: boolean;
  last_checked_at: string | null;
  next_check_at: string | null;
  last_changed_at: string | null;
  last_error: string | null;
  consecutive_failures: number;
  change_count: number;
  open_changes: number;
  performance: {
    available?: boolean;
    fetched_at?: string;
    window_days?: number;
    totals?: {
      impressions_maps?: number;
      impressions_search?: number;
      website_clicks?: number;
      calls?: number;
      directions?: number;
    };
  } | null;
  has_snapshot: boolean;
}

interface GuardChange {
  id: string;
  channel_id: string;
  location_id: string;
  field: string;
  label: string;
  old_value: unknown;
  new_value: unknown;
  source: string;
  detected_at: string;
  acknowledged_at: string | null;
  restored_at: string | null;
  restore_request_id: string | null;
  restorable: boolean;
}

const COPY = {
  en: {
    eyebrow: "LOCAL PRESENCE PROTECTION",
    title: "Sayvors Guard",
    sub: "Watches your Google Business Profile twice a day. If a field changes unexpectedly, you get an alert and can request an approval-gated restore.",
    locations: "Monitored locations",
    changes: "Change history",
    noLocations: "No Google locations are connected yet.",
    connect: "Connect Google",
    noChanges: "No profile changes detected in the last 90 days.",
    loading: "Loading…",
    refresh: "Refresh",
    checkNow: "Check now",
    checking: "Checking…",
    monitoringOn: "Monitoring on",
    monitoringOff: "Monitoring paused",
    pause: "Pause monitoring",
    resume: "Resume monitoring",
    lastChecked: "Last checked",
    nextCheck: "Next check",
    openChanges: "Open changes",
    lastError: "Last error",
    never: "Not checked yet",
    performance: "Last 7 days",
    impressions: "Map views",
    calls: "Calls",
    clicks: "Website clicks",
    directions: "Directions",
    when: "When",
    field: "Field",
    previous: "Previous",
    current: "Current",
    status: "Status",
    actions: "Actions",
    open: "Open",
    acknowledged: "Acknowledged",
    restored: "Restored",
    restorable: "Restorable",
    historyOnly: "History only",
    acknowledge: "Acknowledge",
    select: "Select",
    restoreSelected: "Request restore ({n})",
    restoring: "Requesting…",
    restoreHint: "Select restorable changes from one location. A human still has to approve the restore in Approvals before anything changes on Google.",
    restoreRequested: "Restore request created. Approve it in Approvals before Google is changed.",
    openApprovals: "Open Approvals",
    checkDone: "Check complete: {n} field(s) changed.",
    checkFailed: "Check failed.",
    actionFailed: "Action failed.",
    loadFailed: "Could not load Guard status.",
    retry: "Retry",
    noValue: "(empty)",
    restoreLabel: "Restore",
    statusLoading: "Loading changes…",
  },
  ar: {
    eyebrow: "حماية حضورك المحلي",
    title: "Sayvors Guard",
    sub: "يراقب ملفك التجاري على Google مرتين يومياً. إذا تغيّر حقل بشكل غير متوقع، يصلك تنبيه ويمكنك طلب استعادة تتطلب موافقة.",
    locations: "المواقع المراقبة",
    changes: "سجل التغييرات",
    noLocations: "لم يتم ربط أي موقع Google بعد.",
    connect: "ربط Google",
    noChanges: "لم تُكتشف تغييرات على الملف خلال آخر 90 يوماً.",
    loading: "جارٍ التحميل…",
    refresh: "تحديث",
    checkNow: "افحص الآن",
    checking: "جارٍ الفحص…",
    monitoringOn: "المراقبة مفعّلة",
    monitoringOff: "المراقبة متوقفة",
    pause: "إيقاف المراقبة",
    resume: "استئناف المراقبة",
    lastChecked: "آخر فحص",
    nextCheck: "الفحص التالي",
    openChanges: "تغييرات مفتوحة",
    lastError: "آخر خطأ",
    never: "لم يُفحص بعد",
    performance: "آخر 7 أيام",
    impressions: "مشاهدات الخريطة",
    calls: "المكالمات",
    clicks: "نقرات الموقع",
    directions: "طلبات الاتجاه",
    when: "الوقت",
    field: "الحقل",
    previous: "السابق",
    current: "الحالي",
    status: "الحالة",
    actions: "إجراءات",
    open: "مفتوح",
    acknowledged: "تم الاطلاع",
    restored: "تمت الاستعادة",
    restorable: "قابل للاستعادة",
    historyOnly: "للسجل فقط",
    acknowledge: "تم الاطلاع",
    select: "تحديد",
    restoreSelected: "طلب استعادة ({n})",
    restoring: "جارٍ الطلب…",
    restoreHint: "اختر تغييرات قابلة للاستعادة من موقع واحد. يجب أن يوافق شخص على الاستعادة في الموافقات قبل تغيير Google.",
    restoreRequested: "تم إنشاء طلب الاستعادة. وافق عليه في الموافقات قبل تغيير Google.",
    openApprovals: "فتح الموافقات",
    checkDone: "اكتمل الفحص: تغيّر {n} حقل.",
    checkFailed: "فشل الفحص.",
    actionFailed: "فشل الإجراء.",
    loadFailed: "تعذّر تحميل حالة الحارس.",
    retry: "إعادة المحاولة",
    noValue: "(فارغ)",
    restoreLabel: "استعادة",
    statusLoading: "جارٍ تحميل التغييرات…",
  },
} as const;

function fmtWhen(value: string | null, never: string, locale: string): string {
  if (!value) return never;
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  return d.toLocaleString(locale === "ar" ? "ar-SA" : "en-US", {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

function preview(value: unknown, empty: string): string {
  if (value === null || value === undefined || value === "" || value === "[]" || value === "{}") {
    return empty;
  }
  if (Array.isArray(value)) {
    return value.every((v) => typeof v === "string")
      ? value.join(", ")
      : JSON.stringify(value);
  }
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

export default function GuardPage() {
  const { locale } = useI18n();
  const copy = COPY[locale === "ar" ? "ar" : "en"];
  const queryClient = useQueryClient();
  const [selectedChannel, setSelectedChannel] = useState<string>("");
  const [selectedChanges, setSelectedChanges] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [approvalUrl, setApprovalUrl] = useState<string | null>(null);
  const [requestedKey, setRequestedKey] = useState(0);

  useEffect(() => {
    const fromUrl = new URLSearchParams(window.location.search).get("channel");
    if (fromUrl) setSelectedChannel(fromUrl);
  }, []);

  const locationsQuery = useQuery({
    queryKey: ["guard", "locations"],
    queryFn: () =>
      apiFetch("/api/v1/guard/locations?limit=200") as Promise<{
        items: GuardLocation[];
        total: number;
      }>,
  });
  const locations = locationsQuery.data?.items ?? [];

  useEffect(() => {
    if (!locations.length) return;
    if (!selectedChannel || !locations.some((l) => l.channel_id === selectedChannel)) {
      setSelectedChannel(locations[0].channel_id);
    }
  }, [locations, selectedChannel]);

  const changesQuery = useQuery({
    queryKey: ["guard", "changes", selectedChannel, requestedKey],
    enabled: Boolean(selectedChannel),
    queryFn: () =>
      apiFetch(
        `/api/v1/guard/changes?channel_id=${encodeURIComponent(selectedChannel)}&days=90&limit=100`,
      ) as Promise<{ items: GuardChange[]; total: number }>,
  });
  const changes = changesQuery.data?.items ?? [];
  const selectedLocation = useMemo(
    () => locations.find((l) => l.channel_id === selectedChannel) ?? null,
    [locations, selectedChannel],
  );

  useEffect(() => {
    setSelectedChanges(new Set());
    setNotice(null);
    setApprovalUrl(null);
  }, [selectedChannel]);

  const reload = useCallback(() => {
    setRequestedKey((n) => n + 1);
    void queryClient.invalidateQueries({ queryKey: ["guard"] });
  }, [queryClient]);

  const runAction = useCallback(
    async (key: string, action: () => Promise<void>, success?: string) => {
      setBusy(key);
      setError(null);
      setNotice(null);
      setApprovalUrl(null);
      try {
        await action();
        if (success) setNotice(success);
        reload();
      } catch (e) {
        setError(e instanceof Error ? e.message : copy.actionFailed);
      } finally {
        setBusy(null);
      }
    },
    [copy.actionFailed, reload],
  );

  const toggleMonitoring = (loc: GuardLocation) =>
    runAction(
      `monitor-${loc.channel_id}`,
      async () => {
        await apiFetch(
          `/api/v1/guard/locations/${encodeURIComponent(loc.channel_id)}`,
          {
            method: "PATCH",
            body: JSON.stringify({ monitor_enabled: !loc.monitor_enabled }),
          },
        );
      },
    );

  const checkNow = (loc: GuardLocation) =>
    runAction(
      `check-${loc.channel_id}`,
      async () => {
        const out = (await apiFetch(
          `/api/v1/guard/locations/${encodeURIComponent(loc.channel_id)}/check`,
          { method: "POST" },
        )) as { changed?: number };
        setNotice(copy.checkDone.replace("{n}", String(out.changed ?? 0)));
      },
    );

  const acknowledge = (changeId: string) =>
    runAction(`ack-${changeId}`, async () => {
      await apiFetch("/api/v1/guard/changes/acknowledge", {
        method: "POST",
        body: JSON.stringify({ change_ids: [changeId] }),
      });
    });

  const toggleChange = (id: string) =>
    setSelectedChanges((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const requestRestore = () =>
    runAction(
      "restore",
      async () => {
        const ids = [...selectedChanges];
        if (!ids.length) return;
        const out = (await apiFetch("/api/v1/guard/restore", {
          method: "POST",
          body: JSON.stringify({ change_ids: ids }),
        })) as { request_id: string; approvals_url: string };
        setSelectedChanges(new Set());
        setApprovalUrl(out.approvals_url || `/dashboard/approvals/${out.request_id}`);
        setNotice(copy.restoreRequested);
      },
    );

  const perf = selectedLocation?.performance?.available
    ? selectedLocation.performance.totals
    : null;

  return (
    <div className="team-ui h-full overflow-y-auto">
      <div className="mx-auto w-full max-w-6xl space-y-4 p-3 sm:p-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <p className="text-[10px] font-bold uppercase tracking-[0.16em] text-[var(--ui-ink-2)]">
              {copy.eyebrow}
            </p>
            <h1 className="mt-1 text-[20px] font-bold tracking-tight text-[var(--ui-ink)] sm:text-[24px]">
              {copy.title}
            </h1>
            <p className="mt-1 max-w-3xl text-[12px] leading-relaxed text-[var(--ui-ink-2)] sm:text-[13px]">
              {copy.sub}
            </p>
          </div>
          <button
            type="button"
            onClick={reload}
            disabled={locationsQuery.isFetching || changesQuery.isFetching}
            className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 py-1.5 text-[12px] font-semibold text-[var(--ui-ink)] hover:bg-[var(--ui-sunken)] disabled:opacity-50"
          >
            {copy.refresh}
          </button>
        </div>

        {notice && (
          <div role="status" className="rounded-[8px] border border-emerald-200 bg-emerald-50 px-3 py-2 text-[12px] font-semibold text-emerald-700">
            {notice}
            {approvalUrl && (
              <Link href={approvalUrl} className="ms-2 underline">
                {copy.openApprovals} →
              </Link>
            )}
          </div>
        )}
        {error && (
          <p role="alert" className="rounded-[8px] border border-red-200 bg-red-50 px-3 py-2 text-[12px] font-semibold text-red-700">
            {error}
          </p>
        )}

        {locationsQuery.isPending ? (
          <div className="h-40 animate-pulse rounded-[8px] bg-[var(--ui-sunken)]" aria-label={copy.loading} />
        ) : locationsQuery.isError ? (
          <div className="rounded-[8px] border border-red-200 bg-red-50 px-3 py-2.5 text-[12px] text-red-700">
            {copy.loadFailed}{" "}
            <button type="button" onClick={() => void locationsQuery.refetch()} className="font-bold underline">
              {copy.retry}
            </button>
          </div>
        ) : locations.length === 0 ? (
          <div className="rounded-[8px] border border-dashed border-[var(--ui-line-strong)] bg-[var(--ui-surface)] p-8 text-center">
            <p className="text-[14px] font-semibold text-[var(--ui-ink)]">{copy.noLocations}</p>
            <Link href="/dashboard/locations" className="mt-3 inline-block rounded-[8px] bg-deep-violet px-4 py-2 text-[12px] font-semibold text-white">
              {copy.connect}
            </Link>
          </div>
        ) : (
          <>
            <section className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5 sm:p-4">
              <h2 className="text-[13px] font-bold text-[var(--ui-ink)]">{copy.locations}</h2>
              <div className="mt-2 grid gap-2.5 md:grid-cols-2">
                {locations.map((loc) => {
                  const active = loc.channel_id === selectedChannel;
                  return (
                    <div
                      key={loc.channel_id}
                      className={`rounded-[8px] border p-3 transition ${
                        active
                          ? "border-deep-violet/50 bg-deep-violet/[0.04]"
                          : "border-[var(--ui-line)] bg-[var(--ui-surface)]"
                      }`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <button
                          type="button"
                          onClick={() => setSelectedChannel(loc.channel_id)}
                          className="min-w-0 text-start"
                        >
                          <p className="truncate text-[13px] font-bold text-[var(--ui-ink)]">{loc.name}</p>
                          <p className="mt-0.5 truncate font-mono text-[10.5px] text-[var(--ui-ink-2)]">
                            {loc.location_id}
                          </p>
                        </button>
                        <span
                          className={`shrink-0 rounded-full px-2 py-0.5 text-[10px] font-bold ${
                            loc.monitor_enabled
                              ? "bg-emerald-500/10 text-emerald-700"
                              : "bg-[var(--ui-sunken)] text-[var(--ui-ink-2)]"
                          }`}
                        >
                          {loc.monitor_enabled ? copy.monitoringOn : copy.monitoringOff}
                        </span>
                      </div>
                      <div className="mt-2 grid grid-cols-2 gap-x-3 gap-y-1 text-[11px] text-[var(--ui-ink-2)]">
                        <span>
                          {copy.lastChecked}: {fmtWhen(loc.last_checked_at, copy.never, locale)}
                        </span>
                        <span>
                          {copy.openChanges}: <strong className="text-[var(--ui-ink)]">{loc.open_changes}</strong>
                        </span>
                      </div>
                      {loc.last_error && (
                        <p className="mt-1.5 line-clamp-2 text-[11px] text-red-600">
                          {copy.lastError}: {loc.last_error}
                        </p>
                      )}
                      <div className="mt-2.5 flex flex-wrap gap-2">
                        <button
                          type="button"
                          disabled={busy !== null}
                          onClick={() => void checkNow(loc)}
                          className="rounded-[8px] bg-deep-violet px-2.5 py-1.5 text-[11px] font-semibold text-white disabled:opacity-50"
                        >
                          {busy === `check-${loc.channel_id}` ? copy.checking : copy.checkNow}
                        </button>
                        <button
                          type="button"
                          disabled={busy !== null}
                          onClick={() => void toggleMonitoring(loc)}
                          className="rounded-[8px] border border-[var(--ui-line)] px-2.5 py-1.5 text-[11px] font-semibold text-[var(--ui-ink)] disabled:opacity-50"
                        >
                          {loc.monitor_enabled ? copy.pause : copy.resume}
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>

              {selectedLocation && (
                <div className="mt-3 flex flex-wrap gap-x-5 gap-y-1 border-t border-[var(--ui-line)] pt-2.5 text-[11px] text-[var(--ui-ink-2)]">
                  <span>
                    {copy.nextCheck}: {fmtWhen(selectedLocation.next_check_at, copy.never, locale)}
                  </span>
                  {perf && (
                    <>
                      <span>{copy.performance}:</span>
                      <span>{copy.impressions} {perf.impressions_maps ?? 0}</span>
                      <span>{copy.calls} {perf.calls ?? 0}</span>
                      <span>{copy.clicks} {perf.website_clicks ?? 0}</span>
                      <span>{copy.directions} {perf.directions ?? 0}</span>
                    </>
                  )}
                </div>
              )}
            </section>

            <section className="rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5 sm:p-4">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <h2 className="text-[13px] font-bold text-[var(--ui-ink)]">{copy.changes}</h2>
                  <p className="mt-0.5 max-w-2xl text-[11px] leading-relaxed text-[var(--ui-ink-2)]">
                    {copy.restoreHint}
                  </p>
                </div>
                <button
                  type="button"
                  disabled={selectedChanges.size === 0 || busy !== null}
                  onClick={() => void requestRestore()}
                  className="rounded-[8px] bg-deep-violet px-3 py-1.5 text-[11.5px] font-semibold text-white disabled:opacity-40"
                >
                  {busy === "restore"
                    ? copy.restoring
                    : copy.restoreSelected.replace("{n}", String(selectedChanges.size))}
                </button>
              </div>

              {changesQuery.isPending ? (
                <p className="mt-3 text-[12px] text-[var(--ui-ink-2)]">{copy.statusLoading}</p>
              ) : changesQuery.isError ? (
                <div className="mt-3 rounded-[8px] border border-red-200 bg-red-50 px-3 py-2 text-[12px] text-red-700">
                  {copy.loadFailed}{" "}
                  <button type="button" onClick={() => void changesQuery.refetch()} className="font-bold underline">
                    {copy.retry}
                  </button>
                </div>
              ) : changes.length === 0 ? (
                <p className="mt-3 rounded-[8px] bg-[var(--ui-sunken)] px-3 py-4 text-center text-[12px] text-[var(--ui-ink-2)]">
                  {copy.noChanges}
                </p>
              ) : (
                <div className="mt-3 overflow-x-auto">
                  <table className="w-full min-w-[760px] border-collapse text-start text-[11.5px]">
                    <thead>
                      <tr className="border-b border-[var(--ui-line)] text-[10px] uppercase tracking-[0.08em] text-[var(--ui-ink-2)]">
                        <th className="px-2 py-2 text-start">{copy.select}</th>
                        <th className="px-2 py-2 text-start">{copy.when}</th>
                        <th className="px-2 py-2 text-start">{copy.field}</th>
                        <th className="px-2 py-2 text-start">{copy.previous}</th>
                        <th className="px-2 py-2 text-start">{copy.current}</th>
                        <th className="px-2 py-2 text-start">{copy.status}</th>
                        <th className="px-2 py-2 text-start">{copy.actions}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {changes.map((change) => {
                        const canRestore =
                          change.restorable && !change.restored_at;
                        const status = change.restored_at
                          ? copy.restored
                          : change.acknowledged_at
                            ? copy.acknowledged
                            : change.restorable
                              ? copy.restorable
                              : copy.historyOnly;
                        return (
                          <tr key={change.id} className="border-b border-[var(--ui-line)]/70 last:border-0">
                            <td className="px-2 py-2.5 align-top">
                              <input
                                type="checkbox"
                                aria-label={`${copy.select} ${change.label} ${change.id}`}
                                checked={selectedChanges.has(change.id)}
                                disabled={!canRestore}
                                onChange={() => toggleChange(change.id)}
                              />
                            </td>
                            <td className="whitespace-nowrap px-2 py-2.5 align-top text-[var(--ui-ink-2)]">
                              {fmtWhen(change.detected_at, copy.never, locale)}
                            </td>
                            <td className="px-2 py-2.5 align-top font-semibold text-[var(--ui-ink)]">
                              {change.label}
                            </td>
                            <td className="max-w-[220px] break-words px-2 py-2.5 align-top text-[var(--ui-ink-2)]">
                              {preview(change.old_value, copy.noValue)}
                            </td>
                            <td className="max-w-[220px] break-words px-2 py-2.5 align-top text-[var(--ui-ink)]">
                              {preview(change.new_value, copy.noValue)}
                            </td>
                            <td className="whitespace-nowrap px-2 py-2.5 align-top">
                              <span className="rounded-full bg-[var(--ui-sunken)] px-2 py-0.5 text-[10px] font-bold text-[var(--ui-ink-2)]">
                                {status}
                              </span>
                            </td>
                            <td className="px-2 py-2.5 align-top">
                              {!change.acknowledged_at && !change.restored_at && (
                                <button
                                  type="button"
                                  disabled={busy !== null}
                                  onClick={() => void acknowledge(change.id)}
                                  className="rounded-[8px] border border-[var(--ui-line)] px-2 py-1 text-[10.5px] font-semibold text-[var(--ui-ink)] disabled:opacity-50"
                                >
                                  {copy.acknowledge}
                                </button>
                              )}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          </>
        )}
      </div>
    </div>
  );
}
