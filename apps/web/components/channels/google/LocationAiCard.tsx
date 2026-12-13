"use client";

import Link from "next/link";
import { useState } from "react";

import { useI18n } from "@/lib/i18n/I18nProvider";
import AiReplySettings from "./AiReplySettings";

/**
 * One location's AI settings, collapsed until opened.
 *
 * Why collapsed: at 300 branches each mounted card fires its own config and
 * pending reads. Only the card someone opens should talk to the API, while
 * the bulk apply still reaches every location from inside it.
 */

const COPY = {
  en: { settings: "AI settings", hide: "Hide", locations: "Locations" },
  ar: { settings: "إعدادات الذكاء الاصطناعي", hide: "إخفاء", locations: "المواقع" },
};

export default function LocationAiCard({
  channelId,
  name,
  bulkChannelIds,
}: {
  channelId: string;
  name: string;
  bulkChannelIds: string[];
}) {
  const { locale } = useI18n();
  const copy = COPY[locale === "ar" ? "ar" : "en"];
  const [open, setOpen] = useState(false);

  return (
    <div className="rounded-[8px] border border-ink/[0.06] bg-white dark:border-fog/[0.06] dark:bg-ink">
      <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3">
        <p className="min-w-0 truncate text-[14px] font-semibold text-ink dark:text-fog">
          {name}
        </p>
        <div className="flex shrink-0 items-center gap-2">
          <Link
            href="/dashboard/locations"
            className="text-[11px] font-semibold text-deep-violet hover:underline"
          >
            {copy.locations} →
          </Link>
          <button
            type="button"
            onClick={() => setOpen((v) => !v)}
            aria-expanded={open}
            className="rounded-[8px] border border-ink/10 px-3 py-1.5 text-[11.5px] font-semibold text-ink/60 transition hover:bg-ink/[0.03] dark:border-fog/10 dark:text-fog/60 dark:hover:bg-fog/[0.05]"
          >
            {open ? copy.hide : copy.settings}
          </button>
        </div>
      </div>
      {open && (
        <div className="border-t border-ink/[0.06] p-4 dark:border-fog/[0.08]">
          <AiReplySettings channelId={channelId} bulkChannelIds={bulkChannelIds} />
        </div>
      )}
    </div>
  );
}
