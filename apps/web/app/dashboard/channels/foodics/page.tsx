"use client";

import Link from "next/link";

import FoodicsBranches from "@/components/integrations/FoodicsBranches";
import FoodicsCard from "@/components/integrations/FoodicsCard";
import { useI18n } from "@/lib/i18n/I18nProvider";

/**
 * The Foodics hub: connection + settings for the POS integration, reached
 * from the Channels page like every other channel's management page.
 */

const COPY = {
  en: {
    back: "Channels",
    title: "Foodics POS",
    sub: "Connect your restaurant's Foodics account and manage what Sayvors may read.",
  },
  ar: {
    back: "القنوات",
    title: "Foodics POS",
    sub: "اربط حساب Foodics لمطعمك وأدر ما يمكن لـ Sayvors قراءته.",
  },
};

export default function FoodicsPage() {
  const { locale } = useI18n();
  const copy = COPY[locale === "ar" ? "ar" : "en"];

  return (
    <div className="team-ui h-full overflow-y-auto">
      <div className="mx-auto w-full max-w-4xl px-4 py-5 sm:px-6">
        <Link
          href="/dashboard/channels"
          className="text-[11.5px] font-semibold text-ink/45 transition hover:text-ink dark:text-fog/45 dark:hover:text-fog"
        >
          ← {copy.back}
        </Link>

        <header className="mt-2 flex items-center gap-3">
          <span
            aria-hidden
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-[8px] bg-[#EF4B24]/10 text-[17px] font-black text-[#EF4B24]"
          >
            F
          </span>
          <div className="min-w-0">
            <h1 className="truncate text-[17px] font-bold leading-tight text-[var(--ui-ink)]">
              {copy.title}
            </h1>
            <p className="mt-0.5 truncate text-[12.5px] leading-snug text-[var(--ui-ink-2)]">
              {copy.sub}
            </p>
          </div>
        </header>

        <div className="mt-5 space-y-4">
          <FoodicsCard />
          <FoodicsBranches />
        </div>
      </div>
    </div>
  );
}
