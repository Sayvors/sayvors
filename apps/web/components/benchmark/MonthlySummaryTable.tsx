"use client";

import { useI18n } from "@/lib/i18n/I18nProvider";
import type { SubjectMonthlySummary } from "@/lib/api-benchmark";

const FOCUS =
  "focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-[#3D1D6E]";

function monthLabel(iso: string): string {
  const d = new Date(`${iso}T00:00:00Z`);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString(undefined, { month: "short", year: "numeric", timeZone: "UTC" });
}

export default function MonthlySummaryTable({
  subjects,
  loading,
  error,
  onRetry,
}: {
  subjects: SubjectMonthlySummary[];
  loading: boolean;
  error: unknown;
  onRetry: () => void;
}) {
  const { t } = useI18n();
  const b = t.benchmark.compare;

  const months = Array.from(
    new Set(subjects.flatMap((s) => s.months.map((m) => m.month_start)))
  ).sort();

  return (
    <section className="mt-4 rounded-[8px] border border-[var(--ui-line)] bg-white p-4 sm:p-5">
      <header className="max-w-3xl">
        <p className="text-[10px] font-bold uppercase tracking-[0.14em] text-[#B0338A]">History</p>
        <h2 className="mt-1 text-[18px] font-bold text-[#14101F]">Monthly history</h2>
        <p className="mt-1 text-[11px] leading-relaxed text-[#3B2D5E]">
          Durable month-by-month competitor summary. Old months stay even when the review window changes.
        </p>
      </header>

      {error ? (
        <div role="alert" className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-[8px] border border-[#FF4F6E]/35 bg-white px-3 py-2">
          <p className="text-[11px] font-semibold text-[#B3123A]">Could not load monthly history.</p>
          <button type="button" onClick={onRetry} className={`inline-flex min-h-11 items-center rounded-[8px] border border-[#3D1D6E]/25 bg-white px-3 text-[10px] font-bold text-[#3D1D6E] ${FOCUS}`}>
            {t.common.retry}
          </button>
        </div>
      ) : null}

      {loading ? (
        <p className="mt-3 text-[11px] text-[#6F6685]">Loading monthly history…</p>
      ) : months.length === 0 ? (
        <p className="mt-3 text-[11px] text-[#6F6685]">No monthly summary yet. It fills after reviews are fetched/refreshed.</p>
      ) : (
        <div className="mt-3 overflow-x-auto">
          <table className="min-w-full border-collapse text-left text-[11px]">
            <thead>
              <tr className="border-b border-[var(--ui-line)] text-[#6F6685]">
                <th className="py-2 pr-3 font-semibold">Month</th>
                {subjects.map((s) => (
                  <th key={s.key} className="py-2 pr-3 font-semibold">
                    <span dir="auto" className="block max-w-[160px] truncate" title={s.name ?? s.key}>{s.name ?? s.key}</span>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {months.map((month) => (
                <tr key={month} className="border-b border-[var(--ui-line)] align-top">
                  <td className="py-2 pr-3 font-medium text-[#14101F] whitespace-nowrap">{monthLabel(month)}</td>
                  {subjects.map((s) => {
                    const m = s.months.find((x) => x.month_start === month);
                    return (
                      <td key={`${s.key}-${month}`} className="py-2 pr-3 text-[#3B2D5E]">
                        {m ? (
                          <div className="space-y-0.5">
                            <div><span className="font-semibold text-[#14101F]">{m.review_count}</span> reviews</div>
                            <div>{m.avg_rating == null ? "—" : `${m.avg_rating.toFixed(2)} ★`}</div>
                            <div className="text-[10px] text-[#6F6685]">
                              {m.positive_count}+ / {m.neutral_count}= / {m.negative_count}-
                              {m.coverage_capped ? " · capped" : ""}
                            </div>
                          </div>
                        ) : (
                          <span className="text-[#9A93AD]">—</span>
                        )}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}