"use client";

import { useState } from "react";
import Link from "next/link";

import { useI18n } from "@/lib/i18n/I18nProvider";

type GuideCopy = ReturnType<typeof useI18n>["t"]["analytics"]["locations"];

interface Tip {
  title: keyof GuideCopy;
  body: keyof GuideCopy;
  /* Optional action: the tip is only useful if the owner can go do it. */
  link?: { href: string; label: keyof GuideCopy };
}

/* Google's own verification guidance, compressed to one line each.
 * Unverified branches get the "how to pass" list; verified ones get the
 * "don't lose it" list, because the common failure after success is an
 * edit that triggers a fresh review. */
const UNVERIFIED_TIPS: Tip[] = [
  { title: "verificationTipNameTitle", body: "verificationTipName" },
  { title: "verificationTipPhoneTitle", body: "verificationTipPhone" },
  {
    title: "verificationTipSearchConsoleTitle",
    body: "verificationTipSearchConsole",
    link: {
      href: "https://search.google.com/search-console",
      label: "verificationTipSearchConsoleLink",
    },
  },
  { title: "verificationTipVideoTitle", body: "verificationTipVideo" },
  { title: "verificationTipDocsTitle", body: "verificationTipDocs" },
  { title: "verificationTipNoEditTitle", body: "verificationTipNoEdit" },
  { title: "verificationTipPostcardTitle", body: "verificationTipPostcard" },
  { title: "verificationTipSupportTitle", body: "verificationTipSupport" },
];

const VERIFIED_TIPS: Tip[] = [
  { title: "verificationTipSettleTitle", body: "verificationTipSettle" },
  { title: "verificationTipStableTitle", body: "verificationTipStable" },
  { title: "verificationTipPhoneTitle", body: "verificationTipPhone" },
  { title: "verificationTipIssuesTitle", body: "verificationTipIssues" },
];

export default function VerificationGuide({
  verified,
  /* Where the header action goes. Defaults to Sayvors' own verification page;
     pass null where that link would be a no-op or a duplicate. */
  actionHref = "/dashboard/verification",
}: {
  verified: boolean;
  actionHref?: string | null;
}) {
  const { t } = useI18n();
  const copy = t.analytics.locations;
  // Unverified profiles need the help up front; verified ones get a quiet card.
  const [open, setOpen] = useState(!verified);
  const tips = verified ? VERIFIED_TIPS : UNVERIFIED_TIPS;
  const dot = verified ? "bg-emerald-500" : "bg-amber-500";

  return (
    <section
      aria-label={copy.verificationGuideTitle}
      className="rounded-[10px] border border-ink/[0.06] bg-white p-4 dark:border-fog/[0.08] dark:bg-ink"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="flex items-center gap-2 text-[13px] font-bold text-ink dark:text-fog">
            <span
              aria-hidden
              className={`h-2 w-2 shrink-0 rounded-full ${dot}`}
            />
            {verified
              ? copy.verificationGuideVerifiedTitle
              : copy.verificationGuideTitle}
          </h3>
          <p className="mt-0.5 text-[11.5px] text-ink/50 dark:text-fog/50">
            {verified
              ? copy.verificationGuideVerifiedSubtitle
              : copy.verificationGuideSubtitle}
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {actionHref && (
            <Link
              href={actionHref}
              className="rounded-[8px] border border-ink/[0.08] bg-white px-2.5 py-1.5 text-[11px] font-semibold text-ink/70 transition hover:border-deep-violet/30 hover:text-deep-violet dark:border-fog/[0.08] dark:bg-ink dark:text-fog/70 dark:hover:text-violet-soft"
            >
              {copy.verificationGuideOpenVerification}
            </Link>
          )}
          <button
            type="button"
            onClick={() => setOpen((value) => !value)}
            aria-expanded={open}
            className="rounded-[8px] px-2 py-1.5 text-[11px] font-semibold text-ink/50 transition hover:bg-ink/[0.04] hover:text-ink dark:text-fog/50 dark:hover:bg-fog/[0.06] dark:hover:text-fog"
          >
            {open ? copy.verificationGuideCollapse : copy.verificationGuideExpand}
          </button>
        </div>
      </div>

      {open && (
        <ul className="mt-3 grid gap-x-6 gap-y-2.5 sm:grid-cols-2">
          {tips.map((tip) => (
            <li key={tip.title} className="flex min-w-0 gap-2">
              <span
                aria-hidden
                className={`mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full ${dot}`}
              />
              <div className="min-w-0">
                <p className="text-[12px] font-semibold leading-snug text-ink dark:text-fog">
                  {copy[tip.title]}
                </p>
                <p className="text-[11.5px] leading-relaxed text-ink/55 dark:text-fog/55">
                  {copy[tip.body]}
                </p>
                {tip.link && (
                  <a
                    href={tip.link.href}
                    target="_blank"
                    rel="noreferrer"
                    className="mt-0.5 inline-flex text-[11px] font-semibold text-deep-violet underline underline-offset-2 hover:text-deep-violet/80 dark:text-violet-soft"
                  >
                    {/* Never render a bare arrow if a locale lags behind. */}
                    {copy[tip.link.label] || "Search Console"} ↗
                  </a>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
