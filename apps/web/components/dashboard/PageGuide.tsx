"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";

import { setChatOpen } from "@/lib/chat-store";
import { useI18n } from "@/lib/i18n/I18nProvider";
import { pageGuideCopy, pageGuideFor } from "@/lib/page-guides";
import { useTour } from "@/components/tour/TourProvider";

const UI = {
  en: {
    label: "Page guide",
    tour: "Tour this page",
    full: "Full guide",
    ask: "Ask Sayvors",
    dismiss: "Dismiss page guide",
  },
  ar: {
    label: "دليل الصفحة",
    tour: "جولة هذه الصفحة",
    full: "الدليل الكامل",
    ask: "اسأل Sayvors",
    dismiss: "إخفاء دليل الصفحة",
  },
} as const;

/**
 * One-line, route-aware guidance under the header.
 *
 * The map in `lib/page-guides` is the single source: the strip, the Help hub's
 * page directory, and the “Full guide” anchors all read the same entries.
 */
export default function PageGuide() {
  const pathname = usePathname();
  const { locale } = useI18n();
  const { startPageTour, hasPageTour } = useTour();
  const entry = pageGuideFor(pathname);
  const [hydrated, setHydrated] = useState(false);
  const [dismissed, setDismissed] = useState(false);

  useEffect(() => {
    try {
      setDismissed(
        sessionStorage.getItem(`sayvors.pageGuide.${pathname}`) === "1",
      );
    } catch {
      setDismissed(false);
    }
    setHydrated(true);
  }, [pathname]);

  if (!entry || !hydrated || dismissed) return null;

  const copy = pageGuideCopy(entry, locale);
  const ui = UI[locale === "ar" ? "ar" : "en"];
  const storageKey = `sayvors.pageGuide.${pathname}`;

  return (
    <div
      data-tour="page-guide"
      className="flex shrink-0 flex-wrap items-center gap-x-2 gap-y-0.5 border-b border-ink/[0.06] bg-white/75 px-4 py-1 text-[10.5px] leading-relaxed text-ink/50 dark:border-fog/[0.06] dark:bg-fog/[0.03] dark:text-fog/50"
    >
      <span className="font-bold uppercase tracking-[0.08em] text-ink/35 dark:text-fog/35">
        {ui.label}
      </span>
      <span className="min-w-0">
        <strong className="font-semibold text-ink/70 dark:text-fog/70">
          {copy.title}
        </strong>
        <span className="mx-1 text-ink/25 dark:text-fog/25">—</span>
        {copy.body}
      </span>
      {hasPageTour && (
        <button
          type="button"
          onClick={startPageTour}
          className="font-semibold text-deep-violet underline underline-offset-2"
        >
          {ui.tour}
        </button>
      )}
      <Link
        href={`/dashboard/help#${entry.anchor}`}
        className="font-semibold text-deep-violet underline underline-offset-2"
      >
        {ui.full} →
      </Link>
      <button
        type="button"
        onClick={() => setChatOpen(true)}
        className="font-semibold text-deep-violet underline underline-offset-2"
      >
        {ui.ask}
      </button>
      <button
        type="button"
        onClick={() => {
          setDismissed(true);
          try {
            sessionStorage.setItem(storageKey, "1");
          } catch {
            /* session-only */
          }
        }}
        aria-label={ui.dismiss}
        title={ui.dismiss}
        className="ms-auto flex h-5 w-5 items-center justify-center rounded-full text-ink/35 transition hover:bg-ink/[0.06] hover:text-ink dark:text-fog/35 dark:hover:bg-fog/[0.08] dark:hover:text-fog"
      >
        ×
      </button>
    </div>
  );
}
