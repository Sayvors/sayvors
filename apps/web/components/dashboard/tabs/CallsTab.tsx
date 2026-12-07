"use client";

import { useI18n } from "@/lib/i18n/I18nProvider";

function fill(s: string, vars: Record<string, string | number>): string {
  return Object.entries(vars).reduce(
    (out, [key, value]) => out.replaceAll(`{${key}}`, String(value)),
    s,
  );
}

interface CallsTabProps {
  channelSlug: string;
  channelName: string;
}

/**
 * Call history.
 *
 * The previous version listed invented calls with durations and outcomes.
 * Sayvors has no call-log API for tenants yet, so this shows an honest empty
 * state instead of numbers nobody could verify.
 */
export default function CallsTab({ channelName }: CallsTabProps) {
  const { t } = useI18n();
  const tb = t.channelHub.workspace.tab;

  return (
    <div className="p-4 sm:p-6">
      <div className="mx-auto max-w-3xl space-y-6">
        <section>
          <h2 className="mb-1 text-[15px] font-bold text-ink">{tb.recentCalls}</h2>
          <p className="mb-4 text-[13px] text-ink/60">{fill(tb.recentCallsSub, { name: channelName })}</p>

          <div className="rounded-[8px] border-2 border-white bg-white/80 p-6 text-center">
            <p className="text-[13px] font-semibold text-ink/60">No calls recorded yet.</p>
            <p className="mx-auto mt-1 max-w-md text-[12px] text-ink/40">
              Call history appears here once voice calling is connected for this channel.
            </p>
          </div>
        </section>
      </div>
    </div>
  );
}
