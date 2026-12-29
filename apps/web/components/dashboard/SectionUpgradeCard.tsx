"use client";

import Link from "next/link";
import { useI18n } from "@/lib/i18n/I18nProvider";

/** One contextual upgrade card per gated section/tab (never a crown on every row). */
export default function SectionUpgradeCard({
  sectionLabel,
  plansHref = "/dashboard/settings?tab=planBilling&view=plans",
}: {
  sectionLabel: string;
  plansHref?: string;
}) {
  const { t } = useI18n();
  return (
    <section
      role="status"
      aria-label={t.ia.upgradeTitle}
      className="mx-auto max-w-lg rounded-[12px] border border-ink/[0.07] bg-white p-6 text-center shadow-[0_18px_40px_-32px_rgba(61,29,110,0.45)] dark:border-fog/[0.07] dark:bg-[#1d1636] dark:shadow-none"
    >
      <p className="text-[10px] font-bold uppercase tracking-[0.16em] text-deep-violet dark:text-violet-soft">
        {sectionLabel}
      </p>
      <h2 className="mt-2 text-[17px] font-bold text-ink dark:text-fog">{t.ia.upgradeTitle}</h2>
      <p className="mt-1.5 text-[12.5px] leading-relaxed text-ink/65 dark:text-fog/65">
        {t.ia.upgradeBody}
      </p>
      <Link
        href={plansHref}
        className="mt-4 inline-flex h-9 items-center rounded-[8px] bg-deep-violet px-4 text-[12px] font-bold text-white transition hover:bg-deep-violet/90 focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet"
      >
        {t.ia.seePlans}
      </Link>
    </section>
  );
}
