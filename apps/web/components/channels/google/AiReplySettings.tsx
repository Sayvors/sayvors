"use client";

import { useEffect, useState } from "react";

import { apiFetch } from "@/lib/api-rag";
import { useI18n } from "@/lib/i18n/I18nProvider";

/**
 * Per-location AI reply settings (the block that used to live on the Channels
 * page). Self-contained: it reads and writes the channel's auto-reply config
 * and shows how many review replies are waiting for approval.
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
    enabled: "AI answers reviews",
    pending: "{count} waiting for approval",
    approval: "Who approves",
    auto: "Auto (★4-5)",
    approvalMode: "Approval",
    autoHint: "High-star reviews post automatically; low ones wait for you.",
    approvalHint: "Every reply waits for your approval.",
    tone: "Tone",
    tones: { friendly: "Friendly", professional: "Professional", apologetic: "Apologetic", playful: "Playful" },
    voice: "Custom instructions",
    voicePh: "House rules, forbidden phrases, the way you sign off…",
    save: "Save",
    saving: "Saving…",
    saved: "Saved.",
    saveFail: "Could not save the AI settings.",
    loadFail: "Could not load the AI settings.",
    toggleFail: "Could not change the AI switch.",
  },
  ar: {
    title: "ردود الذكاء الاصطناعي",
    sub: "كيف يرد المساعد على تقييمات Google لهذا الموقع.",
    enabled: "الذكاء الاصطناعي يرد على التقييمات",
    pending: "{count} بانتظار الموافقة",
    approval: "من يوافق",
    auto: "تلقائي (★4-5)",
    approvalMode: "موافقة",
    autoHint: "التقييمات العالية تُنشر تلقائياً، والمنخفضة تنتظرك.",
    approvalHint: "كل رد ينتظر موافقتك.",
    tone: "النبرة",
    tones: { friendly: "ودّية", professional: "احترافية", apologetic: "اعتذارية", playful: "مرحة" },
    voice: "تعليمات مخصصة",
    voicePh: "قواعد النشاط، عبارات ممنوعة، طريقة التوقيع…",
    save: "حفظ",
    saving: "جارٍ الحفظ…",
    saved: "تم الحفظ.",
    saveFail: "تعذّر حفظ إعدادات الذكاء الاصطناعي.",
    loadFail: "تعذّر تحميل إعدادات الذكاء الاصطناعي.",
    toggleFail: "تعذّر تغيير مفتاح الذكاء الاصطناعي.",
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

export default function AiReplySettings({ channelId }: { channelId: string }) {
  const { locale } = useI18n();
  const copy: Copy = COPY[locale === "ar" ? "ar" : "en"];
  const [cfg, setCfg] = useState<AutoReplyConfig | null>(null);
  const [pending, setPending] = useState(0);
  const [approval, setApproval] = useState<"auto" | "approval">("auto");
  const [tone, setTone] = useState<string>("friendly");
  const [voice, setVoice] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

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

  const enabled = !!cfg?.enabled;

  return (
    <section className="rounded-[8px] border border-ink/[0.07] bg-white p-4 dark:border-fog/[0.07] dark:bg-ink">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="text-[14px] font-semibold text-ink dark:text-fog">
            {copy.title}
          </h3>
          <p className="mt-0.5 text-[11.5px] text-ink/45 dark:text-fog/45">
            {copy.sub}
          </p>
        </div>
        {pending > 0 && (
          <span className="rounded-full bg-amber-500/15 px-2 py-0.5 text-[10.5px] font-bold text-amber-700 dark:text-amber-300">
            {fill(copy.pending, { count: pending })}
          </span>
        )}
      </div>

      <div className="mt-3 flex items-center justify-between gap-4 border-t border-ink/[0.06] pt-3 dark:border-fog/[0.08]">
        <p className="text-[12.5px] font-semibold text-ink dark:text-fog">
          {copy.enabled}
        </p>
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

      <fieldset disabled={!enabled || busy} className="mt-3 space-y-3 disabled:opacity-50">
        <div>
          <p className="text-[11px] font-bold uppercase tracking-[0.1em] text-ink/40 dark:text-fog/40">
            {copy.approval}
          </p>
          <div className="mt-1 flex gap-1.5">
            {(
              [
                { key: "auto", label: copy.auto, hint: copy.autoHint },
                { key: "approval", label: copy.approvalMode, hint: copy.approvalHint },
              ] as const
            ).map((mode) => (
              <button
                key={mode.key}
                type="button"
                onClick={() => setApproval(mode.key)}
                aria-pressed={approval === mode.key}
                title={mode.hint}
                className={`rounded-[8px] border px-3 py-1.5 text-[11.5px] font-semibold transition ${
                  approval === mode.key
                    ? "border-deep-violet bg-deep-violet text-white"
                    : "border-ink/10 text-ink/60 hover:bg-ink/[0.03] dark:border-fog/10 dark:text-fog/60"
                }`}
              >
                {mode.label}
              </button>
            ))}
          </div>
        </div>

        <label className="block">
          <span className="text-[11px] font-bold uppercase tracking-[0.1em] text-ink/40 dark:text-fog/40">
            {copy.tone}
          </span>
          <select
            value={tone}
            onChange={(e) => setTone(e.target.value)}
            className="mt-1 h-9 w-full rounded-[8px] border border-ink/10 bg-white px-2 text-[12.5px] text-ink outline-none dark:border-fog/10 dark:bg-ink dark:text-fog"
          >
            {TONES.map((key) => (
              <option key={key} value={key}>
                {copy.tones[key]}
              </option>
            ))}
            {!TONES.includes(tone as (typeof TONES)[number]) && (
              <option value={tone}>{tone}</option>
            )}
          </select>
        </label>

        <label className="block">
          <span className="text-[11px] font-bold uppercase tracking-[0.1em] text-ink/40 dark:text-fog/40">
            {copy.voice}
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

        <button
          type="button"
          onClick={() => void save()}
          disabled={busy}
          className="rounded-[8px] bg-deep-violet px-3.5 py-2 text-[11.5px] font-semibold text-white transition hover:bg-deep-violet/90 disabled:opacity-50"
        >
          {busy ? copy.saving : copy.save}
        </button>
      </fieldset>

      {notice && (
        <p
          role={notice.kind === "err" ? "alert" : "status"}
          className={`mt-2 text-[11.5px] font-semibold ${
            notice.kind === "ok" ? "text-emerald-600" : "text-red-600"
          }`}
        >
          {notice.text}
        </p>
      )}
    </section>
  );
}
