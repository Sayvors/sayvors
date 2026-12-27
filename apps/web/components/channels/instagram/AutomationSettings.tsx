"use client";

import { useEffect, useState } from "react";

import { apiFetch } from "@/lib/api-rag";
import { useI18n } from "@/lib/i18n/I18nProvider";

/**
 * Per-channel AI automation for Instagram.
 *
 * Two independent loops, each with its own switch:
 * - DMs: the AI answers direct messages (auto_reply_configs.enabled).
 * - Comments: Autopilot classifies each comment and may reply or hide spam
 *   (instagram_automation_settings) - criticism is never hidden.
 *
 * Every toggle saves immediately (optimistic, rolled back on failure) and
 * every write is confirmed by the server's response, never assumed.
 */

interface CommentAutomation {
  channel_id: string;
  enabled: boolean;
  auto_reply: boolean;
  auto_hide: boolean;
  dry_run: boolean;
  min_confidence: number;
  daily_action_cap: number;
  hourly_action_cap: number;
  use_post_context: boolean;
  use_thread_context: boolean;
  use_prefilter: boolean;
}

const COPY = {
  en: {
    title: "Automation",
    sub: "What the AI may do on its own for this account. Every action is logged in the inbox.",
    dms: "Direct messages",
    dmsHint: "The assistant answers incoming DMs with your business facts. A person taking over a thread pauses it automatically.",
    aiDms: "AI answers DMs",
    comments: "Comments",
    commentsHint: "Autopilot reads each new comment: it answers questions and complaints, hides spam, and sends anything uncertain to you.",
    autopilot: "Comment Autopilot",
    reply: "Reply to comments",
    hide: "Hide spam and abuse",
    hideHint: "Criticism is never hidden - only spam, scams and abuse.",
    dryRun: "Dry run",
    dryRunHint: "Record what the AI would do without posting or hiding.",
    postContext: "Read the post being commented on",
    postContextHint: "The AI knows the caption and type of the post, so 'is this available?' is answered in context. Costs one extra API call per comment.",
    threadContext: "Read the comment being replied to",
    threadContextHint: "In a thread, the AI sees the earlier comment it answers.",
    prefilter: "Skip comments that need no reply",
    prefilterHint: "Emoji-only comments, your own comments and bare thank-yous are settled without calling the AI. Off = every comment is read by the model.",
    confidence: "Minimum confidence",
    confidenceHint: "Below this the comment goes to you instead of being answered.",
    dailyCap: "Daily action cap",
    dailyCapHint: "The most automated replies and hides per day for this account.",
    hourlyCap: "Hourly action cap",
    hourlyCapHint: "The most automated actions per hour for this account. Prevents bursts.",
    saved: "Saved.",
    saveFail: "Could not save.",
    loadFail: "Could not load the automation settings.",
    retry: "Retry",
    noChannel: "No Instagram channel found for this account yet.",
  },
  ar: {
    title: "الأتمتة",
    sub: "ما يمكن للذكاء الاصطناعي فعله تلقائياً لهذا الحساب. كل إجراء يُسجَّل في صندوق الوارد.",
    dms: "الرسائل المباشرة",
    dmsHint: "المساعد يرد على الرسائل الواردة بمعلومات نشاطك. عندما يتولى شخص المحادثة يتوقف تلقائياً.",
    aiDms: "الذكاء الاصطناعي يرد على الرسائل",
    comments: "التعليقات",
    commentsHint: "الطيار الآلي يقرأ كل تعليق: يجيب الأسئلة والشكاوى، يخفي السبام، ويرسل ما هو غير واضح إليك.",
    autopilot: "الطيار الآلي للتعليقات",
    reply: "الرد على التعليقات",
    hide: "إخفاء السبام والإساءة",
    hideHint: "النقد لا يُخفى أبداً — فقط السبام والاحتيال والإساءة.",
    dryRun: "تشغيل تجريبي",
    dryRunHint: "سجّل ما سيفعله الذكاء الاصطناعي دون نشر أو إخفاء.",
    postContext: "قراءة المنشور الذي عليه التعليق",
    postContextHint: "يعرف الذكاء الاصطناعي نص المنشور ونوعه، فيُجاب «هل هذا متوفر؟» في سياقه. يكلّف طلباً إضافياً واحداً لكل تعليق.",
    threadContext: "قراءة التعليق الذي يُرَد عليه",
    threadContextHint: "في المحادثة المتسلسلة يرى الذكاء الاصطناعي التعليق السابق الذي يجيب عليه.",
    prefilter: "تخطّي التعليقات التي لا تحتاج رداً",
    prefilterHint: "التعليقات الرمزية فقط، وتعليقاتك أنت، والشكر المجرّد تُحسم دون استدعاء الذكاء الاصطناعي. إيقافه = يقرأ النموذج كل تعليق.",
    confidence: "الحد الأدنى للثقة",
    confidenceHint: "أقل من ذلك يُرسل التعليق إليك بدلاً من الإجابة عليه.",
    dailyCap: "سقف الإجراءات اليومي",
    dailyCapHint: "أقصى عدد ردود وإخفاءات تلقائية يومياً لهذا الحساب.",
    hourlyCap: "سقف الإجراءات في الساعة",
    hourlyCapHint: "أقصى عدد إجراءات تلقائية في الساعة لهذا الحساب. يمنع التدفق المفاجئ.",
    saved: "تم الحفظ.",
    saveFail: "تعذّر الحفظ.",
    loadFail: "تعذّر تحميل إعدادات الأتمتة.",
    retry: "إعادة المحاولة",
    noChannel: "لا توجد قناة إنستغرام لهذا الحساب بعد.",
  },
} as const;

type Copy = (typeof COPY)["en"];

function Toggle({
  label,
  hint,
  checked,
  disabled,
  busy,
  onChange,
}: {
  label: string;
  hint?: string;
  checked: boolean;
  disabled?: boolean;
  busy?: boolean;
  onChange: (next: boolean) => void;
}) {
  return (
    <div className="flex items-center justify-between gap-4 border-t border-[var(--ui-line)] py-3 first:border-0 first:pt-0 last:pb-0">
      <div className="min-w-0">
        <p className="text-[12.5px] font-semibold text-[var(--ui-text)]">{label}</p>
        {hint && (
          <p className="mt-0.5 text-[11px] leading-relaxed text-[var(--ui-ink-2)]">{hint}</p>
        )}
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        aria-label={label}
        disabled={disabled || busy}
        onClick={() => onChange(!checked)}
        className={`relative h-6 w-11 shrink-0 rounded-full transition disabled:opacity-40 ${
          checked ? "bg-[var(--ui-ink)]" : "bg-[var(--ui-line-strong)]"
        }`}
      >
        <span
          className={`absolute top-0.5 h-5 w-5 rounded-full bg-white shadow transition-all ${
            checked ? "left-[22px]" : "left-0.5"
          }`}
        />
      </button>
    </div>
  );
}

function NumberField({
  label,
  hint,
  value,
  step,
  min,
  max,
  disabled,
  onSave,
}: {
  label: string;
  hint: string;
  value: number;
  step: number;
  min: number;
  max: number;
  disabled?: boolean;
  onSave: (next: number) => void;
}) {
  const [draft, setDraft] = useState(String(value));
  useEffect(() => setDraft(String(value)), [value]);
  const parsed = Number(draft);
  const valid = Number.isFinite(parsed) && parsed >= min && parsed <= max;
  return (
    <div className="flex items-center justify-between gap-4 border-t border-[var(--ui-line)] py-3">
      <div className="min-w-0">
        <p className="text-[12.5px] font-semibold text-[var(--ui-text)]">{label}</p>
        <p className="mt-0.5 text-[11px] leading-relaxed text-[var(--ui-ink-2)]">{hint}</p>
      </div>
      <div className="flex shrink-0 items-center gap-1.5">
        <input
          aria-label={label}
          inputMode="decimal"
          value={draft}
          disabled={disabled}
          onChange={(e) => setDraft(e.target.value)}
          className="h-8 w-20 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2 text-[12px] tabular-nums text-[var(--ui-text)] focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-[var(--ui-line-strong)]"
        />
        <button
          type="button"
          disabled={disabled || !valid || parsed === value}
          onClick={() => onSave(parsed)}
          className="h-8 rounded-[8px] border border-[var(--ui-line)] px-2.5 text-[11px] font-semibold text-[var(--ui-text)] disabled:opacity-35"
        >
          ✓
        </button>
      </div>
    </div>
  );
}

export default function AutomationSettings({
  channelId,
  igId,
}: {
  channelId: string | null;
  igId: string;
}) {
  const { locale } = useI18n();
  const copy = COPY[locale === "ar" ? "ar" : "en"] as Copy;
  const [dmEnabled, setDmEnabled] = useState<boolean | null>(null);
  const [auto, setAuto] = useState<CommentAutomation | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setError(null);
    const loads: Promise<void>[] = [
      apiFetch(`/api/v1/meta/instagram/${encodeURIComponent(igId)}/automation`).then(
        (data) => {
          if (!cancelled) setAuto(data as CommentAutomation);
        },
      ),
    ];
    if (channelId) {
      loads.push(
        apiFetch(`/api/v1/channels/${encodeURIComponent(channelId)}/autoreply`).then(
          (data) => {
            if (!cancelled) setDmEnabled(!!(data as { enabled?: boolean }).enabled);
          },
        ),
      );
    }
    Promise.all(loads).catch((e: unknown) => {
      if (!cancelled) {
        setError(e instanceof Error ? e.message : copy.loadFail);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [channelId, igId, copy.loadFail]);

  const flash = (message: string) => {
    setNotice(message);
    window.setTimeout(() => setNotice(null), 2500);
  };

  const saveDm = async (next: boolean) => {
    if (!channelId) return;
    setBusy("dm");
    const before = dmEnabled;
    setDmEnabled(next); // optimistic; rolled back on failure
    try {
      await apiFetch(`/api/v1/channels/${encodeURIComponent(channelId)}/autoreply`, {
        method: "PUT",
        body: JSON.stringify({ enabled: next }),
      });
      flash(copy.saved);
    } catch (e) {
      setDmEnabled(before);
      setError(e instanceof Error ? e.message : copy.saveFail);
    } finally {
      setBusy(null);
    }
  };

  const patchAuto = async (patch: Partial<CommentAutomation>, key: string) => {
    setBusy(key);
    const before = auto;
    if (auto) setAuto({ ...auto, ...patch });
    try {
      const saved = await apiFetch(
        `/api/v1/meta/instagram/${encodeURIComponent(igId)}/automation`,
        { method: "PUT", body: JSON.stringify(patch) },
      );
      setAuto(saved as CommentAutomation);
      flash(copy.saved);
    } catch (e) {
      setAuto(before);
      setError(e instanceof Error ? e.message : copy.saveFail);
    } finally {
      setBusy(null);
    }
  };

  if (error && auto === null && dmEnabled === null) {
    return (
      <section className="ui-panel bg-[var(--ui-surface)] p-6">
        <p role="alert" className="text-[13px] font-semibold text-red-600">
          {error}{" "}
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="font-bold underline"
          >
            {copy.retry}
          </button>
        </p>
      </section>
    );
  }

  const commentsOn = !!auto?.enabled;

  return (
    <div className="mt-6 space-y-4">
      <div>
        <h2 className="text-[15px] font-semibold text-[var(--ui-text)]">{copy.title}</h2>
        <p className="mt-0.5 max-w-2xl text-[12px] leading-relaxed text-[var(--ui-ink-2)]">
          {copy.sub}
        </p>
      </div>

      {notice && (
        <p role="status" className="rounded-[8px] bg-emerald-50 px-3 py-2 text-[12px] font-semibold text-emerald-700 ring-1 ring-emerald-200">
          {notice}
        </p>
      )}
      {error && (
        <p role="alert" className="rounded-[8px] bg-red-50 px-3 py-2 text-[12px] font-semibold text-red-700 ring-1 ring-red-200">
          {error}
        </p>
      )}

      <div className="grid gap-4 lg:grid-cols-2">
        <section className="ui-panel bg-[var(--ui-surface)] p-5">
          <div className="flex items-baseline justify-between gap-2">
            <h3 className="text-[13px] font-bold text-[var(--ui-text)]">{copy.dms}</h3>
            <span
              className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide ${
                dmEnabled ? "bg-emerald-500/10 text-emerald-600" : "bg-[var(--ui-sunken)] text-[var(--ui-ink-2)]"
              }`}
            >
              {dmEnabled ? "On" : "Off"}
            </span>
          </div>
          <p className="mt-0.5 text-[11px] leading-relaxed text-[var(--ui-ink-2)]">{copy.dmsHint}</p>
          {channelId ? (
            <div className="mt-2">
              <Toggle
                label={copy.aiDms}
                checked={!!dmEnabled}
                busy={busy === "dm"}
                onChange={(next) => void saveDm(next)}
              />
            </div>
          ) : (
            <p className="mt-3 text-[11px] text-[var(--ui-ink-2)]">{copy.noChannel}</p>
          )}
        </section>

        <section className="ui-panel bg-[var(--ui-surface)] p-5">
          <div className="flex items-baseline justify-between gap-2">
            <h3 className="text-[13px] font-bold text-[var(--ui-text)]">{copy.comments}</h3>
            <span
              className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide ${
                commentsOn ? "bg-emerald-500/10 text-emerald-600" : "bg-[var(--ui-sunken)] text-[var(--ui-ink-2)]"
              }`}
            >
              {commentsOn ? "On" : "Off"}
            </span>
          </div>
          <p className="mt-0.5 text-[11px] leading-relaxed text-[var(--ui-ink-2)]">{copy.commentsHint}</p>
          <div className="mt-2">
            <Toggle
              label={copy.autopilot}
              checked={commentsOn}
              disabled={!auto}
              busy={busy === "enabled"}
              onChange={(next) => void patchAuto({ enabled: next }, "enabled")}
            />
            <Toggle
              label={copy.reply}
              checked={!!auto?.auto_reply}
              disabled={!commentsOn}
              busy={busy === "auto_reply"}
              onChange={(next) => void patchAuto({ auto_reply: next }, "auto_reply")}
            />
            <Toggle
              label={copy.hide}
              hint={copy.hideHint}
              checked={!!auto?.auto_hide}
              disabled={!commentsOn}
              busy={busy === "auto_hide"}
              onChange={(next) => void patchAuto({ auto_hide: next }, "auto_hide")}
            />
            <Toggle
              label={copy.dryRun}
              hint={copy.dryRunHint}
              checked={!!auto?.dry_run}
              disabled={!commentsOn}
              busy={busy === "dry_run"}
              onChange={(next) => void patchAuto({ dry_run: next }, "dry_run")}
            />
            <Toggle
              label={copy.postContext}
              hint={copy.postContextHint}
              checked={!!auto?.use_post_context}
              disabled={!commentsOn}
              busy={busy === "use_post_context"}
              onChange={(next) => void patchAuto({ use_post_context: next }, "use_post_context")}
            />
            <Toggle
              label={copy.threadContext}
              hint={copy.threadContextHint}
              checked={!!auto?.use_thread_context}
              disabled={!commentsOn}
              busy={busy === "use_thread_context"}
              onChange={(next) => void patchAuto({ use_thread_context: next }, "use_thread_context")}
            />
            <Toggle
              label={copy.prefilter}
              hint={copy.prefilterHint}
              checked={!!auto?.use_prefilter}
              disabled={!commentsOn}
              busy={busy === "use_prefilter"}
              onChange={(next) => void patchAuto({ use_prefilter: next }, "use_prefilter")}
            />
            {auto && (
              <>
                <NumberField
                  label={copy.confidence}
                  hint={copy.confidenceHint}
                  value={auto.min_confidence}
                  step={0.05}
                  min={0}
                  max={1}
                  disabled={!commentsOn}
                  onSave={(next) => void patchAuto({ min_confidence: next }, "min_confidence")}
                />
                <NumberField
                  label={copy.dailyCap}
                  hint={copy.dailyCapHint}
                  value={auto.daily_action_cap}
                  step={1}
                  min={0}
                  max={1000}
                  disabled={!commentsOn}
                  onSave={(next) => void patchAuto({ daily_action_cap: next }, "daily_action_cap")}
                />
                <NumberField
                  label={copy.hourlyCap}
                  hint={copy.hourlyCapHint}
                  value={auto.hourly_action_cap}
                  step={1}
                  min={0}
                  max={1000}
                  disabled={!commentsOn}
                  onSave={(next) => void patchAuto({ hourly_action_cap: next }, "hourly_action_cap")}
                />
              </>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}
