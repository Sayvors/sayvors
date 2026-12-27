"use client";

import { useCallback, useEffect, useState } from "react";

import { apiFetch } from "@/lib/api-rag";
import { useI18n } from "@/lib/i18n/I18nProvider";

/**
 * AI post recommendations: grounded ideas the tenant can send to the
 * composer, copy, or dismiss.
 *
 * The rationale line is not decoration - it names the signal the idea came
 * from (review theme, service, peak hour), so the tenant can judge it.
 */

interface Recommendation {
  id: string;
  title: string;
  description: string;
  hashtags: string[];
  keywords: string[];
  rationale: string | null;
  best_time: string | null;
  score: number;
  status: string;
  created_at: string | null;
  signals: {
    language?: string;
    themes?: { topic: string; sentiment: string; count: number }[];
    services?: string[];
    peak_hours?: string[];
    follower_growth_30d?: number | null;
  };
}

const COPY = {
  en: {
    title: "Recommended posts",
    sub: "Ideas built from your own signals: review themes, your services, when your audience writes, follower movement.",
    generate: "Generate ideas",
    generating: "Thinking…",
    empty: "No ideas yet. Generate a few - they are grounded in your data, never invented.",
    use: "Use in composer",
    copy: "Copy",
    copied: "Copied",
    dismiss: "Dismiss",
    why: "Why",
    basis: "Basis",
    bestTime: "Best time",
    loadFail: "Could not load the ideas.",
    generateFail: "Could not generate ideas.",
    retry: "Retry",
  },
  ar: {
    title: "منشورات مقترحة",
    sub: "أفكار مبنية على إشاراتك: موضوعات التقييمات، خدماتك، وقت كتابة جمهورك، حركة المتابعين.",
    generate: "توليد أفكار",
    generating: "جارٍ التفكير…",
    empty: "لا أفكار بعد. ولّد بعضها — مبنية على بياناتك لا مُختلقة.",
    use: "استخدمها في المحرر",
    copy: "نسخ",
    copied: "تم النسخ",
    dismiss: "تجاهل",
    why: "السبب",
    basis: "الأساس",
    bestTime: "أفضل وقت",
    loadFail: "تعذّر تحميل الأفكار.",
    generateFail: "تعذّر توليد الأفكار.",
    retry: "إعادة المحاولة",
  },
};

function basisOf(item: Recommendation): string[] {
  const signals = item.signals ?? {};
  const chips: string[] = [];
  if (signals.language) chips.push(signals.language);
  for (const theme of (signals.themes ?? []).slice(0, 2)) {
    chips.push(`${theme.topic} (${theme.count})`);
  }
  for (const svc of (signals.services ?? []).slice(0, 2)) chips.push(svc);
  if ((signals.peak_hours ?? []).length > 0) chips.push(`peak ${signals.peak_hours![0]}`);
  if (signals.follower_growth_30d != null) {
    const delta = signals.follower_growth_30d;
    chips.push(`${delta > 0 ? "+" : ""}${delta} followers / 30d`);
  }
  return chips;
}

export default function RecommendationsPanel({
  onUseDraft,
}: {
  onUseDraft: (recommendation: { id: string; caption: string }) => void;
}) {
  const { locale } = useI18n();
  const copy = COPY[locale === "ar" ? "ar" : "en"];
  const [items, setItems] = useState<Recommendation[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const rows = await apiFetch("/api/v1/recommendations?status=new&limit=20");
      setItems(rows as Recommendation[]);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : copy.loadFail);
      setItems([]);
    }
  }, [copy.loadFail]);

  useEffect(() => {
    void load();
  }, [load]);

  const generate = async () => {
    setBusy(true);
    setError(null);
    try {
      const created = (await apiFetch("/api/v1/recommendations/generate", {
        method: "POST",
      })) as Recommendation[];
      setItems((prev) => [...(created ?? []), ...(prev ?? [])]);
    } catch (e) {
      setError(e instanceof Error ? e.message : copy.generateFail);
    } finally {
      setBusy(false);
    }
  };

  const dismiss = async (id: string) => {
    setItems((prev) => (prev ?? []).filter((r) => r.id !== id));
    try {
      await apiFetch(`/api/v1/recommendations/${encodeURIComponent(id)}/dismiss`, {
        method: "POST",
      });
    } catch {
      void load(); // put it back if the server refused
    }
  };

  const copyText = async (item: Recommendation) => {
    const text = [
      item.description,
      item.hashtags.length ? item.hashtags.map((h) => `#${h}`).join(" ") : "",
    ].filter(Boolean).join("\n\n");
    try {
      await navigator.clipboard.writeText(text);
      setCopied(item.id);
      window.setTimeout(() => setCopied(null), 1500);
    } catch {
      /* clipboard unavailable: the text is still visible to select */
    }
  };

  return (
    <div className="w-full px-4 py-4 sm:px-6 sm:py-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="text-[16px] font-bold text-ink dark:text-fog">{copy.title}</h2>
          <p className="mt-0.5 max-w-2xl text-[12px] leading-relaxed text-ink/65 dark:text-fog/65">
            {copy.sub}
          </p>
        </div>
        <button
          type="button"
          onClick={() => void generate()}
          disabled={busy}
          className="rounded-[8px] bg-deep-violet px-4 py-2 text-[12px] font-semibold text-white transition hover:bg-deep-violet/90 disabled:opacity-50"
        >
          {busy ? copy.generating : copy.generate}
        </button>
      </div>

      {error && (
        <div role="alert" className="mt-3 flex items-center gap-2 rounded-[8px] bg-red-50 px-3 py-2 text-[12px] font-semibold text-red-700 ring-1 ring-red-200">
          <span className="min-w-0 flex-1">{error}</span>
          <button type="button" onClick={() => void load()} className="underline underline-offset-2">
            {copy.retry}
          </button>
        </div>
      )}

      {items === null ? (
        <div className="mt-4 space-y-2" aria-hidden>
          {[0, 1].map((i) => (
            <div key={i} className="h-36 animate-pulse rounded-[8px] bg-[var(--ui-sunken)]" />
          ))}
        </div>
      ) : items.length === 0 ? (
        <p className="mt-4 rounded-[8px] border border-dashed border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-4 py-8 text-center text-[12.5px] text-[var(--ui-ink-2)]">
          {copy.empty}
        </p>
      ) : (
        <ul className="mt-4 grid gap-3 sm:grid-cols-2">
          {items.map((item) => (
            <li
              key={item.id}
              className="flex flex-col rounded-[8px] border border-ink/[0.07] bg-white p-4 dark:border-fog/[0.07] dark:bg-ink"
            >
              <p className="text-[13.5px] font-bold text-ink dark:text-fog">{item.title}</p>
              <p className="mt-1 line-clamp-4 text-[12.5px] leading-relaxed text-ink/60 dark:text-fog/60">
                {item.description}
              </p>
              {(item.hashtags.length > 0 || item.keywords.length > 0) && (
                <p className="mt-2 flex flex-wrap gap-1">
                  {item.hashtags.map((tag) => (
                    <span key={tag} className="rounded-full bg-deep-violet/10 px-2 py-0.5 text-[10px] font-semibold text-deep-violet">
                      #{tag}
                    </span>
                  ))}
                  {item.keywords.map((kw) => (
                    <span key={kw} className="rounded-full bg-ink/[0.05] px-2 py-0.5 text-[10px] font-semibold text-ink/65 dark:bg-fog/[0.06] dark:text-fog/65">
                      {kw}
                    </span>
                  ))}
                </p>
              )}
              {item.rationale && (
                <p className="mt-2 text-[11px] leading-relaxed text-ink/65 dark:text-fog/65">
                  <span className="font-bold uppercase tracking-wide">{copy.why}</span>{" "}
                  {item.rationale}
                </p>
              )}
              {basisOf(item).length > 0 && (
                <p className="mt-1.5 flex flex-wrap items-center gap-1">
                  <span className="text-[9px] font-bold uppercase tracking-[0.1em] text-ink/65 dark:text-fog/65">
                    {copy.basis}
                  </span>
                  {basisOf(item).map((chip) => (
                    <span
                      key={chip}
                      className="rounded-full bg-ink/[0.05] px-1.5 py-0.5 text-[9.5px] font-semibold text-ink/65 dark:bg-fog/[0.06] dark:text-fog/65"
                    >
                      {chip}
                    </span>
                  ))}
                </p>
              )}
              {item.best_time && (
                <p className="mt-1 text-[11px] font-semibold text-emerald-600">
                  {copy.bestTime}: {item.best_time}
                </p>
              )}
              <div className="mt-auto flex flex-wrap items-center gap-1.5 pt-3">
                <button
                  type="button"
                  onClick={() =>
                    onUseDraft({
                      id: item.id,
                      caption: [
                        item.description,
                        item.hashtags.map((h) => `#${h}`).join(" "),
                      ].filter(Boolean).join("\n\n"),
                    })
                  }
                  className="rounded-[8px] bg-ink px-3 py-1.5 text-[11px] font-semibold text-fog transition hover:bg-ink/85 dark:bg-fog dark:text-ink"
                >
                  {copy.use}
                </button>
                <button
                  type="button"
                  onClick={() => void copyText(item)}
                  className="rounded-[8px] border border-ink/10 px-3 py-1.5 text-[11px] font-semibold text-ink/60 transition hover:bg-ink/[0.04] dark:border-fog/10 dark:text-fog/60"
                >
                  {copied === item.id ? copy.copied : copy.copy}
                </button>
                <button
                  type="button"
                  onClick={() => void dismiss(item.id)}
                  className="ms-auto text-[11px] font-semibold text-ink/65 underline underline-offset-2 dark:text-fog/65"
                >
                  {copy.dismiss}
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
