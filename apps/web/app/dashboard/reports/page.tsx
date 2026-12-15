"use client";

import { useCallback, useEffect, useState } from "react";

import { apiFetch } from "@/lib/api-rag";
import { useI18n } from "@/lib/i18n/I18nProvider";

/**
 * Monthly location reports: generate one now, download the archive.
 *
 * The list is the stored reports (one per location per month); generating is
 * idempotent, so the button doubles as "rebuild". The monthly worker emails
 * the same rows on the 1st.
 */

interface Report {
  id: string;
  channel_id: string;
  month: string;
  status: string;
  has_pdf: boolean;
  size_bytes: number;
  sent_at: string | null;
  created_at: string | null;
  overview: {
    health: number | null;
    grade: string | null;
    reviews: number | null;
    avg_rating: number | null;
    reply_rate: number | null;
    messages: number | null;
  } | null;
}

interface LocationChannel {
  id: string;
  display_name: string | null;
  status: string;
}

const COPY = {
  en: {
    title: "Reports",
    sub: "A monthly report per location: profile health, reviews, response times, visibility, tickets and what to fix next.",
    location: "Location",
    month: "Month",
    language: "Language",
    generate: "Generate report",
    generating: "Building…",
    empty: "No reports yet. Pick a location and a month, then generate one.",
    download: "Download",
    pdf: "PDF",
    html: "HTML",
    emailed: "Emailed",
    health: "Health",
    replied: "Replied",
    msgs: "Msgs",
    loadFail: "Could not load the reports.",
    generateFail: "Could not generate the report.",
    retry: "Retry",
    allLocations: "All locations",
  },
  ar: {
    title: "التقارير",
    sub: "تقرير شهري لكل موقع: صحة الملف، التقييمات، أوقات الاستجابة، الظهور، التذاكر، وما يجب إصلاحه.",
    location: "الموقع",
    month: "الشهر",
    language: "اللغة",
    generate: "إنشاء تقرير",
    generating: "جارٍ الإنشاء…",
    empty: "لا توجد تقارير بعد. اختر موقعاً وشهراً ثم أنشئ تقريراً.",
    download: "تنزيل",
    pdf: "PDF",
    html: "HTML",
    emailed: "أُرسل بالبريد",
    health: "الصحة",
    replied: "تم الرد",
    msgs: "رسائل",
    loadFail: "تعذّر تحميل التقارير.",
    generateFail: "تعذّر إنشاء التقرير.",
    retry: "إعادة المحاولة",
    allLocations: "كل المواقع",
  },
};

function lastMonth(): string {
  const now = new Date();
  const prev = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth() - 1, 1));
  return `${prev.getUTCFullYear()}-${String(prev.getUTCMonth() + 1).padStart(2, "0")}`;
}

export default function ReportsPage() {
  const { locale } = useI18n();
  const copy = COPY[locale === "ar" ? "ar" : "en"];
  const [locations, setLocations] = useState<LocationChannel[]>([]);
  const [channelId, setChannelId] = useState("");
  const [month, setMonth] = useState(lastMonth);
  const [language, setLanguage] = useState<"en" | "ar">("en");
  const [rows, setRows] = useState<Report[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const data = await apiFetch("/api/v1/reports?limit=100");
      setRows(data as Report[]);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : copy.loadFail);
      setRows([]);
    }
  }, [copy.loadFail]);

  useEffect(() => {
    void load();
    apiFetch("/api/v1/channels?limit=100").then(
      (data) => {
        const google = ((data.channels ?? []) as (LocationChannel & { platform: string })[])
          .filter((c) => c.platform === "google_reviews" && c.status === "active");
        setLocations(google);
        if (google[0]) setChannelId((id) => id || google[0].id);
      },
      () => setLocations([]),
    );
  }, [load]);

  const generate = async () => {
    if (!channelId || busy) return;
    setBusy(true);
    setError(null);
    try {
      await apiFetch("/api/v1/reports/generate", {
        method: "POST",
        body: JSON.stringify({ channel_id: channelId, month, language }),
      });
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : copy.generateFail);
    } finally {
      setBusy(false);
    }
  };

  const nameOf = (id: string) =>
    locations.find((l) => l.id === id)?.display_name || id.slice(0, 8);
  const size = (n: number) => (n >= 1024 ? `${Math.round(n / 1024)} KB` : `${n} B`);

  return (
    <div className="team-ui h-full overflow-y-auto p-4 pb-24 sm:p-6">
      <div className="mx-auto w-full max-w-4xl">
        <h1 className="text-[20px] font-bold text-[var(--ui-ink)]">{copy.title}</h1>
        <p className="mt-0.5 max-w-2xl text-[12.5px] leading-relaxed text-[var(--ui-ink-2)]">
          {copy.sub}
        </p>

        <div className="mt-5 flex flex-wrap items-end gap-2 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3.5">
          <label className="block">
            <span className="mb-1 block text-[10px] font-bold uppercase tracking-[0.1em] text-[var(--ui-ink-2)]">
              {copy.location}
            </span>
            <select
              value={channelId}
              onChange={(e) => setChannelId(e.target.value)}
              className="h-9 min-w-[220px] rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2.5 text-[12px] font-semibold text-[var(--ui-ink)] outline-none"
            >
              {locations.length === 0 && <option value="">{copy.allLocations}</option>}
              {locations.map((l) => (
                <option key={l.id} value={l.id}>
                  {l.display_name || l.id.slice(0, 8)}
                </option>
              ))}
            </select>
          </label>
          <label className="block">
            <span className="mb-1 block text-[10px] font-bold uppercase tracking-[0.1em] text-[var(--ui-ink-2)]">
              {copy.month}
            </span>
            <input
              type="month"
              value={month}
              onChange={(e) => setMonth(e.target.value)}
              className="h-9 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2.5 text-[12px] font-semibold text-[var(--ui-ink)] outline-none"
            />
          </label>
          <button
            type="button"
            onClick={() => void generate()}
            disabled={busy || !channelId}
            className="h-9 rounded-[8px] bg-deep-violet px-4 text-[12px] font-semibold text-white transition hover:bg-deep-violet/90 disabled:opacity-40"
          >
            {busy ? copy.generating : copy.generate}
          </button>
          <label className="block">
            <span className="mb-1 block text-[10px] font-bold uppercase tracking-[0.1em] text-[var(--ui-ink-2)]">
              {copy.language}
            </span>
            <select
              value={language}
              onChange={(e) => setLanguage(e.target.value as "en" | "ar")}
              className="h-9 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2.5 text-[12px] font-semibold text-[var(--ui-ink)] outline-none"
            >
              <option value="en">English</option>
              <option value="ar">العربية</option>
            </select>
          </label>
        </div>

        {error && (
          <div role="alert" className="mt-3 flex items-center gap-2 rounded-[8px] bg-red-50 px-3 py-2 text-[12px] font-semibold text-red-700 ring-1 ring-red-200">
            <span className="min-w-0 flex-1">{error}</span>
            <button type="button" onClick={() => void load()} className="underline underline-offset-2">
              {copy.retry}
            </button>
          </div>
        )}

        <div className="mt-4 overflow-hidden rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)]">
          {rows === null ? (
            <div className="space-y-2 p-3" aria-hidden>
              {[0, 1, 2].map((i) => (
                <div key={i} className="h-12 animate-pulse rounded-[8px] bg-[var(--ui-sunken)]" />
              ))}
            </div>
          ) : rows.length === 0 ? (
            <p className="px-4 py-8 text-center text-[12.5px] text-[var(--ui-ink-2)]">{copy.empty}</p>
          ) : (
            <ul className="divide-y divide-[var(--ui-line)]">
              {rows.map((r) => (
                <li key={r.id} className="flex flex-wrap items-center gap-2 px-4 py-3">
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-[12.5px] font-semibold text-[var(--ui-ink)]">
                      {nameOf(r.channel_id)} · {r.month}
                    </span>
                    {r.overview && (
                      <span className="mt-1 flex flex-wrap gap-1">
                        {r.overview.health != null && (
                          <span className="rounded-full bg-deep-violet/10 px-2 py-0.5 text-[10px] font-semibold text-deep-violet">
                            {copy.health} {r.overview.health}/100
                          </span>
                        )}
                        {r.overview.reviews != null && (
                          <span className="rounded-full bg-ink/[0.05] px-2 py-0.5 text-[10px] font-semibold text-ink/55 dark:bg-fog/[0.06] dark:text-fog/55">
                            ★ {r.overview.avg_rating ?? "—"} · {r.overview.reviews}
                          </span>
                        )}
                        {r.overview.reply_rate != null && (
                          <span className="rounded-full bg-emerald-500/10 px-2 py-0.5 text-[10px] font-semibold text-emerald-600">
                            {copy.replied} {r.overview.reply_rate}%
                          </span>
                        )}
                        {r.overview.messages != null && (
                          <span className="rounded-full bg-ink/[0.05] px-2 py-0.5 text-[10px] font-semibold text-ink/55 dark:bg-fog/[0.06] dark:text-fog/55">
                            {copy.msgs} {r.overview.messages}
                          </span>
                        )}
                      </span>
                    )}
                    <span className="block text-[11px] text-[var(--ui-ink-2)]">
                      {r.has_pdf ? copy.pdf : copy.html} · {size(r.size_bytes)}
                      {r.sent_at ? ` · ${copy.emailed}` : ""}
                    </span>
                  </span>
                  <a
                    href={`/api/v1/reports/${encodeURIComponent(r.id)}/download`}
                    className="rounded-[8px] border border-[var(--ui-line)] px-3 py-1.5 text-[11.5px] font-semibold text-[var(--ui-ink)] transition hover:bg-[var(--ui-sunken)]"
                  >
                    {copy.download}
                  </a>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
}
