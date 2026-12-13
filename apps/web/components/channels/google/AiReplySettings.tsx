"use client";

import { useEffect, useState } from "react";

import { apiFetch } from "@/lib/api-rag";
import { useI18n } from "@/lib/i18n/I18nProvider";

/**
 * Per-location AI reply settings for a Google channel.
 *
 * Self-contained: it reads and writes the channel's auto-reply config and
 * shows how many review replies are waiting for approval.
 *
 * Endpoints (unchanged): GET/PUT /channels/{id}/autoreply and
 * GET /channels/{id}/reviews?status=pending_approval.
 */

interface AutoReplyConfig {
  enabled: boolean;
  approval_mode?: string;
  tone?: string;
  custom_instructions?: string | null;
}

const COPY = {
  en: {
    title: "AI replies",
    sub: "How the assistant answers this location's Google reviews.",
    on: "On",
    off: "Off",
    enabled: "AI answers reviews",
    pending: "{count} waiting for approval",
    approval: "Who approves",
    auto: "Auto for ★4-5",
    autoHint: "High-star reviews post automatically; low ones wait for you.",
    approvalMode: "Approve everything",
    approvalHint: "Every reply waits for your approval.",
    tone: "Tone",
    tones: { friendly: "Friendly", professional: "Professional", apologetic: "Apologetic", playful: "Playful" },
    voice: "Custom instructions",
    voicePh: "House rules, forbidden phrases, the way you sign off…",
    save: "Save changes",
    saving: "Saving…",
    saved: "Saved.",
    saveFail: "Could not save the AI settings.",
    loadFail: "Could not load the AI settings.",
    toggleFail: "Could not change the AI switch.",
    applyAll: "Apply to all {count} locations",
    applyConfirm: "Really apply to all?",
    applying: "Applying {done}/{total}…",
    bulkDone: "Applied to {done} locations.",
    bulkPartial: "Applied to {done} locations, {failed} failed.",
    bulkFail: "Could not apply to all locations.",
  },
  ar: {
    title: "ردود الذكاء الاصطناعي",
    sub: "كيف يرد المساعد على تقييمات Google لهذا الموقع.",
    on: "مفعّل",
    off: "مغلق",
    enabled: "الذكاء الاصطناعي يرد على التقييمات",
    pending: "{count} بانتظار الموافقة",
    approval: "من يوافق",
    auto: "تلقائي لـ ★4-5",
    autoHint: "التقييمات العالية تُنشر تلقائياً، والمنخفضة تنتظرك.",
    approvalMode: "موافقة على الكل",
    approvalHint: "كل رد ينتظر موافقتك.",
    tone: "النبرة",
    tones: { friendly: "ودّية", professional: "احترافية", apologetic: "اعتذارية", playful: "مرحة" },
    voice: "تعليمات مخصصة",
    voicePh: "قواعد النشاط، عبارات ممنوعة، طريقة التوقيع…",
    save: "حفظ التغييرات",
    saving: "جارٍ الحفظ…",
    saved: "تم الحفظ.",
    saveFail: "تعذّر حفظ إعدادات الذكاء الاصطناعي.",
    loadFail: "تعذّر تحميل إعدادات الذكاء الاصطناعي.",
    toggleFail: "تعذّر تغيير مفتاح الذكاء الاصطناعي.",
    applyAll: "تطبيق على كل المواقع ({count})",
    applyConfirm: "تطبيق فعلاً على الكل؟",
    applying: "جارٍ التطبيق {done}/{total}…",
    bulkDone: "طُبّق على {done} موقعاً.",
    bulkPartial: "طُبّق على {done} موقعاً وفشل {failed}.",
    bulkFail: "تعذّر التطبيق على كل المواقع.",
  },
};

type Copy = (typeof COPY)["en"];

const TONES = ["friendly", "professional", "apologetic", "playful"] as const;

function fill(s: string, vars: Record<string, string | number>): string {
  return Object.entries(vars).reduce(
    (out, [key, value]) => out.replaceAll(`{${key}}`, String(value)),
    s,
  );
}

function SparkleGlyph() {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" className="h-4 w-4" aria-hidden>
      <path d="M12 3.5l1.9 4.9 4.9 1.9-4.9 1.9L12 17.1l-1.9-4.9L5.2 10.3l4.9-1.9L12 3.5Z" />
      <path d="M18.5 15.5l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8.8-2Z" />
    </svg>
  );
}

export default function AiReplySettings({
  channelId,
  bulkChannelIds = [],
}: {
  channelId: string;
  /** Every location's channel id, for the 'apply to all' fan-out. */
  bulkChannelIds?: string[];
}) {
  const { locale } = useI18n();
  const copy: Copy = COPY[locale === "ar" ? "ar" : "en"];
  const [cfg, setCfg] = useState<AutoReplyConfig | null>(null);
  const [pending, setPending] = useState(0);
  const [approval, setApproval] = useState<"auto" | "approval">("auto");
  const [tone, setTone] = useState<string>("friendly");
  const [voice, setVoice] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  // Bulk apply: the same settings to every location, in small parallel
  // batches so 300 branches do not open 300 sockets at once.
  const [bulkBusy, setBulkBusy] = useState(false);
  const [bulkConfirm, setBulkConfirm] = useState(false);
  const [bulkProgress, setBulkProgress] = useState<{ done: number; total: number } | null>(null);

  useEffect(() => {
    let cancelled = false;
    Promise.all([
      apiFetch(`/api/v1/channels/${encodeURIComponent(channelId)}/autoreply`),
      apiFetch(
        `/api/v1/channels/${encodeURIComponent(channelId)}/reviews?status=pending_approval&limit=1`,
      ).catch(() => ({ pending: 0 })),
    ]).then(
      ([config, reviews]) => {
        if (cancelled) return;
        const c = config as AutoReplyConfig;
        setCfg(c);
        setApproval(c.approval_mode === "approval" ? "approval" : "auto");
        setTone(c.tone ?? "friendly");
        setVoice(c.custom_instructions ?? "");
        setPending((reviews as { pending?: number }).pending ?? 0);
      },
      (e: unknown) => {
        if (!cancelled) {
          setNotice({
            kind: "err",
            text: e instanceof Error ? e.message : copy.loadFail,
          });
        }
      },
    );
    return () => {
      cancelled = true;
    };
  }, [channelId, copy.loadFail]);

  useEffect(() => {
    // A mass action must not stay armed: same rule as the delete confirms.
    if (!bulkConfirm) return;
    const id = window.setTimeout(() => setBulkConfirm(false), 4000);
    return () => window.clearTimeout(id);
  }, [bulkConfirm]);

  const toggle = async (enabled: boolean) => {
    setBusy(true);
    setNotice(null);
    const before = cfg;
    setCfg((prev) => (prev ? { ...prev, enabled } : prev));
    try {
      const saved = (await apiFetch(
        `/api/v1/channels/${encodeURIComponent(channelId)}/autoreply`,
        { method: "PUT", body: JSON.stringify({ enabled }) },
      )) as AutoReplyConfig;
      setCfg(saved);
    } catch (e) {
      setCfg(before);
      setNotice({
        kind: "err",
        text: e instanceof Error ? e.message : copy.toggleFail,
      });
    } finally {
      setBusy(false);
    }
  };

  const save = async () => {
    setBusy(true);
    setNotice(null);
    try {
      const saved = (await apiFetch(
        `/api/v1/channels/${encodeURIComponent(channelId)}/autoreply`,
        {
          method: "PUT",
          body: JSON.stringify({
            approval_mode: approval,
            tone,
            custom_instructions: voice,
          }),
        },
      )) as AutoReplyConfig;
      setCfg(saved);
      setNotice({ kind: "ok", text: copy.saved });
    } catch (e) {
      setNotice({
        kind: "err",
        text: e instanceof Error ? e.message : copy.saveFail,
      });
    } finally {
      setBusy(false);
    }
  };

  const applyAll = async () => {
    if (bulkChannelIds.length === 0 || bulkBusy) return;
    if (!bulkConfirm) {
      setBulkConfirm(true);
      return;
    }
    setBulkConfirm(false);
    setBulkBusy(true);
    setNotice(null);
    const body = JSON.stringify({
      enabled,
      approval_mode: approval,
      tone,
      custom_instructions: voice,
    });
    let done = 0;
    let failed = 0;
    const total = bulkChannelIds.length;
    setBulkProgress({ done: 0, total });
    // Batches of five: bounded concurrency keeps the API and the browser calm
    // at 300 branches while staying fast.
    for (let i = 0; i < bulkChannelIds.length; i += 5) {
      const results = await Promise.allSettled(
        bulkChannelIds.slice(i, i + 5).map((id) =>
          apiFetch(`/api/v1/channels/${encodeURIComponent(id)}/autoreply`, {
            method: "PUT",
            body,
          }),
        ),
      );
      for (const r of results) {
        if (r.status === "fulfilled") done += 1;
        else failed += 1;
      }
      setBulkProgress({ done: done + failed, total });
    }
    setBulkBusy(false);
    setBulkProgress(null);
    setNotice({
      kind: failed ? "err" : "ok",
      text: failed
        ? fill(copy.bulkPartial, { done, failed })
        : fill(copy.bulkDone, { done }),
    });
  };

  const enabled = !!cfg?.enabled;
  const dirty =
    cfg !== null &&
    (approval !== (cfg.approval_mode === "approval" ? "approval" : "auto") ||
      tone !== (cfg.tone ?? "friendly") ||
      voice !== (cfg.custom_instructions ?? ""));

  const modes = [
    { key: "auto" as const, label: copy.auto, hint: copy.autoHint },
    { key: "approval" as const, label: copy.approvalMode, hint: copy.approvalHint },
  ];

  return (
    <section className="rounded-[8px] border border-ink/[0.07] bg-white p-4 dark:border-fog/[0.07] dark:bg-ink sm:p-5">
      {/* Identity + state: what this card is, and whether it is on. */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex min-w-0 items-start gap-3">
          <span
            aria-hidden
            className="flex h-9 w-9 shrink-0 items-center justify-center rounded-[8px] bg-deep-violet/10 text-deep-violet"
          >
            <SparkleGlyph />
          </span>
          <div className="min-w-0">
            <h3 className="text-[14px] font-semibold leading-tight text-ink dark:text-fog">
              {copy.title}
            </h3>
            <p className="mt-0.5 text-[11.5px] leading-relaxed text-ink/45 dark:text-fog/45">
              {copy.sub}
            </p>
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          {pending > 0 && (
            <span className="rounded-full bg-amber-500/15 px-2 py-0.5 text-[10.5px] font-bold text-amber-700 dark:text-amber-300">
              {fill(copy.pending, { count: pending })}
            </span>
          )}
          <span
            className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide ${
              enabled
                ? "bg-emerald-500/10 text-emerald-600"
                : "bg-ink/[0.05] text-ink/40 dark:bg-fog/[0.06] dark:text-fog/40"
            }`}
          >
            {enabled ? copy.on : copy.off}
          </span>
        </div>
      </div>

      {/* The master switch gets its own tinted strip - it is the one
          control that disables everything below. */}
      <div className="mt-4 flex items-center justify-between gap-4 rounded-[8px] bg-ink/[0.03] px-3 py-2.5 dark:bg-fog/[0.05]">
        <p className="text-[12.5px] font-semibold text-ink dark:text-fog">{copy.enabled}</p>
        <button
          type="button"
          role="switch"
          aria-checked={enabled}
          aria-label={copy.enabled}
          disabled={busy || cfg === null}
          onClick={() => void toggle(!enabled)}
          className={`relative h-6 w-11 shrink-0 rounded-full transition disabled:opacity-40 ${
            enabled ? "bg-deep-violet" : "bg-ink/15 dark:bg-fog/15"
          }`}
        >
          <span
            className={`absolute top-0.5 h-5 w-5 rounded-full bg-white shadow transition-all ${
              enabled ? "left-[22px]" : "left-0.5"
            }`}
          />
        </button>
      </div>

      <fieldset
        disabled={!enabled || busy}
        className="mt-4 space-y-4 disabled:opacity-50"
      >
        <div>
          <p className="text-[10px] font-bold uppercase tracking-[0.12em] text-ink/40 dark:text-fog/40">
            {copy.approval}
          </p>
          <div className="mt-1.5 grid gap-2 sm:grid-cols-2">
            {modes.map((mode) => {
              const active = approval === mode.key;
              return (
                <button
                  key={mode.key}
                  type="button"
                  onClick={() => setApproval(mode.key)}
                  aria-pressed={active}
                  className={`rounded-[8px] border p-2.5 text-start transition ${
                    active
                      ? "border-deep-violet bg-deep-violet/[0.06]"
                      : "border-ink/10 hover:bg-ink/[0.03] dark:border-fog/10 dark:hover:bg-fog/[0.04]"
                  }`}
                >
                  <span className="flex items-center gap-2 text-[12px] font-semibold text-ink dark:text-fog">
                    <span
                      aria-hidden
                      className={`flex h-3.5 w-3.5 items-center justify-center rounded-full border-2 ${
                        active ? "border-deep-violet" : "border-ink/25 dark:border-fog/25"
                      }`}
                    >
                      {active && <span className="h-1.5 w-1.5 rounded-full bg-deep-violet" />}
                    </span>
                    {mode.label}
                  </span>
                  <span className="mt-0.5 block ps-[22px] text-[10.5px] leading-snug text-ink/45 dark:text-fog/45">
                    {mode.hint}
                  </span>
                </button>
              );
            })}
          </div>
        </div>

        <div>
          <p className="text-[10px] font-bold uppercase tracking-[0.12em] text-ink/40 dark:text-fog/40">
            {copy.tone}
          </p>
          <div className="mt-1.5 flex flex-wrap gap-1.5">
            {TONES.map((key) => (
              <button
                key={key}
                type="button"
                onClick={() => setTone(key)}
                aria-pressed={tone === key}
                className={`rounded-full border px-3 py-1 text-[11.5px] font-semibold transition ${
                  tone === key
                    ? "border-deep-violet bg-deep-violet text-white"
                    : "border-ink/10 text-ink/55 hover:bg-ink/[0.03] dark:border-fog/10 dark:text-fog/55 dark:hover:bg-fog/[0.05]"
                }`}
              >
                {copy.tones[key]}
              </button>
            ))}
          </div>
        </div>

        <label className="block">
          <span className="flex items-baseline justify-between gap-2">
            <span className="text-[10px] font-bold uppercase tracking-[0.12em] text-ink/40 dark:text-fog/40">
              {copy.voice}
            </span>
            <span className="text-[10px] tabular-nums text-ink/35 dark:text-fog/35">
              {voice.length}/2000
            </span>
          </span>
          <textarea
            value={voice}
            onChange={(e) => setVoice(e.target.value)}
            rows={3}
            maxLength={2000}
            placeholder={copy.voicePh}
            className="mt-1 w-full resize-y rounded-[8px] border border-ink/10 bg-white px-3 py-2 text-[12.5px] leading-5 text-ink outline-none focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-ink/20 dark:border-fog/10 dark:bg-ink dark:text-fog"
          />
        </label>
      </fieldset>

      <div className="mt-4 flex flex-wrap items-center gap-2.5 border-t border-ink/[0.06] pt-3 dark:border-fog/[0.08]">
        <button
          type="button"
          onClick={() => void save()}
          disabled={busy || !enabled || !dirty}
          className="rounded-[8px] bg-deep-violet px-3.5 py-2 text-[11.5px] font-semibold text-white transition hover:bg-deep-violet/90 disabled:opacity-40"
        >
          {busy ? copy.saving : copy.save}
        </button>
        {bulkChannelIds.length > 1 && (
          <button
            type="button"
            onClick={() => void applyAll()}
            disabled={busy || bulkBusy || !enabled}
            className={`rounded-[8px] border px-3.5 py-2 text-[11.5px] font-semibold transition disabled:opacity-40 ${
              bulkConfirm
                ? "border-red-300 text-red-600 dark:border-red-500/40 dark:text-red-400"
                : "border-ink/10 text-ink/60 hover:bg-ink/[0.03] dark:border-fog/10 dark:text-fog/60 dark:hover:bg-fog/[0.05]"
            }`}
          >
            {bulkBusy
              ? fill(copy.applying, {
                  done: bulkProgress?.done ?? 0,
                  total: bulkProgress?.total ?? bulkChannelIds.length,
                })
              : bulkConfirm
                ? copy.applyConfirm
                : fill(copy.applyAll, { count: bulkChannelIds.length })}
          </button>
        )}
        {notice && (
          <p
            role={notice.kind === "err" ? "alert" : "status"}
            className={`text-[11.5px] font-semibold ${
              notice.kind === "ok" ? "text-emerald-600" : "text-red-600"
            }`}
          >
            {notice.text}
          </p>
        )}
      </div>
    </section>
  );
}
