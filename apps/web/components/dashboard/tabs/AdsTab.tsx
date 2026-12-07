"use client";

import { useI18n } from "@/lib/i18n/I18nProvider";
import WhatsAppUsageCard from "@/components/channels/WhatsAppUsageCard";

function fill(s: string, vars: Record<string, string | number>): string {
  return Object.entries(vars).reduce(
    (out, [key, value]) => out.replaceAll(`{${key}}`, String(value)),
    s,
  );
}

interface AdsTabProps {
  channelSlug: string;
  channelName: string;
}

/**
 * Messaging spend, from the real usage API.
 *
 * The previous version listed invented campaigns (budgets, clicks, conversion
 * percentages) that never existed. There is no tenant-facing ads API, but
 * WhatsApp's real per-message spend and quota is available, so this tab shows
 * that where it exists and says so plainly otherwise.
 */
export default function AdsTab({ channelSlug, channelName }: AdsTabProps) {
  const { t } = useI18n();
  const tb = t.channelHub.workspace.tab;
  const isWhatsApp = channelSlug === "whatsapp";

  return (
    <div className="p-4 sm:p-6">
      <div className="mx-auto max-w-4xl space-y-5">
        <section>
          <h2 className="mb-1 text-[15px] font-bold text-ink">{tb.adsTitle ?? "Spend & campaigns"}</h2>
          <p className="text-[13px] text-ink/60">{fill(tb.adsSub ?? "Messaging spend for {name}.", { name: channelName })}</p>
        </section>

        {isWhatsApp ? (
          <WhatsAppUsageCard />
        ) : (
          <div className="rounded-[8px] border-2 border-white bg-white/80 p-6 text-center">
            <p className="text-[13px] font-semibold text-ink/60">
              No spend data is available for {channelName} yet.
            </p>
            <p className="mx-auto mt-1 max-w-md text-[12px] text-ink/40">
              Meta messaging spend and quota are reported for WhatsApp. Other
              channels publish nothing we can meter here.
            </p>
          </div>
        )}
      </div>
    </div>
  );
}
