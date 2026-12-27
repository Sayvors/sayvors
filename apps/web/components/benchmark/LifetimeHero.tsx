"use client";

import { useI18n } from "@/lib/i18n/I18nProvider";
import type { ComparisonSubject } from "@/lib/api-benchmark";
import { formatRating } from "@/lib/benchmark-format";
import VerificationBadge from "@/components/shared/VerificationBadge";

/**
 * The two lifetime numbers the page opens with. Everything below this block is
 * window-scoped, so this section must stay visually distinct: a lifetime
 * rating and a lifetime review total are the only numbers that describe the
 * whole listing rather than the admin-selected review window.
 */
export default function LifetimeHero({
  subjects,
  mainKey,
}: {
  subjects: ComparisonSubject[];
  mainKey: string | null;
}) {
  const { t, locale } = useI18n();
  const c = t.benchmark.compare;
  const number = new Intl.NumberFormat(locale === "ar" ? "ar-SA-u-nu-latn" : "en-US");

  return (
    <section
      aria-labelledby="lifetime-title"
      className="mt-4 rounded-[8px] border border-[var(--ui-line)] bg-white p-4 sm:p-5"
    >
      <header className="max-w-3xl">
        <p className="text-[10px] font-bold uppercase tracking-[0.14em] text-[#B0338A]">
          {c.lifetimeTitle}
        </p>
        <h2 id="lifetime-title" className="mt-1 text-[18px] font-bold text-[#14101F]">
          {c.lifetimeRating} · {c.lifetimeReviews}
        </h2>
        <p className="mt-1 text-[11px] leading-relaxed text-[#3B2D5E]">{c.lifetimeDesc}</p>
      </header>

      <div className="mt-4 overflow-x-auto">
        <table className="w-full border-collapse text-left" style={{ minWidth: 560 }}>
          <caption className="sr-only">
            {c.lifetimeTitle}: {c.lifetimeRating} and {c.lifetimeReviews}
          </caption>
          <thead>
            <tr>
              <th
                scope="col"
                className="sticky left-0 z-10 w-[150px] border-b border-r border-[var(--ui-line)] bg-white px-3 py-2 text-[10px] font-bold uppercase tracking-wide text-[#3B2D5E]"
              >
                {c.business}
              </th>
              {subjects.map((subject) => (
                <th
                  key={subject.key}
                  scope="col"
                  className={`min-w-[145px] border-b border-r border-[var(--ui-line)] px-3 py-2 align-bottom last:border-r-0 ${
                    subject.key === mainKey ? "bg-[#F3EEFB]" : "bg-[#FAFAFB]"
                  }`}
                >
                  <span className="block truncate text-[11px] font-bold text-[#14101F]" title={subject.name ?? undefined}>
                    {subject.name || "—"}
                  </span>
                  <span className="mt-0.5 block text-[9px] font-semibold text-[#6F6685]">
                    {subject.key === mainKey
                      ? c.yourBusiness
                      : subject.kind === "own"
                        ? c.yourLocation
                        : c.googleListing}
                  </span>
                  {subject.available && subject.verified ? (
                    <span className="mt-1 block">
                      <VerificationBadge compact status="verified" />
                    </span>
                  ) : null}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            <tr>
              <th
                scope="row"
                className="sticky left-0 z-10 border-b border-r border-[var(--ui-line)] bg-white px-3 py-3 text-[11px] font-semibold text-[#3B2D5E]"
              >
                {c.lifetimeRating}
              </th>
              {subjects.map((subject) => (
                <td
                  key={subject.key}
                  className={`border-b border-r border-[var(--ui-line)] px-3 py-3 last:border-r-0 ${
                    subject.key === mainKey ? "bg-[#F3EEFB]" : ""
                  }`}
                >
                  <span className="block font-display text-[34px] font-bold leading-none tracking-tight text-[#14101F] tabular-nums">
                    {subject.metrics.avg_rating == null ? "—" : formatRating(subject.metrics.avg_rating)}
                  </span>
                  <span className="mt-1 block text-[10px] text-[#6F6685]">/ 5.00</span>
                </td>
              ))}
            </tr>
            <tr>
              <th
                scope="row"
                className="sticky left-0 z-10 border-b border-r border-[var(--ui-line)] bg-white px-3 py-3 text-[11px] font-semibold text-[#3B2D5E]"
              >
                {c.lifetimeReviews}
              </th>
              {subjects.map((subject) => (
                <td
                  key={subject.key}
                  className={`border-b border-r border-[var(--ui-line)] px-3 py-3 last:border-r-0 ${
                    subject.key === mainKey ? "bg-[#F3EEFB]" : ""
                  }`}
                >
                  <span className="block font-display text-[30px] font-bold leading-none tracking-tight text-[#14101F] tabular-nums">
                    {subject.metrics.total_reviews == null
                      ? "—"
                      : number.format(subject.metrics.total_reviews)}
                  </span>
                  {!subject.available && subject.reason ? (
                    <span className="mt-1 block max-w-[180px] text-[9px] leading-snug text-[#B3123A]">
                      {subject.reason}
                    </span>
                  ) : null}
                </td>
              ))}
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  );
}
