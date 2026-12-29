"use client";

import { useI18n } from "@/lib/i18n/I18nProvider";

export interface TablePaginationLabels {
  perPage: string;
  showing: string;
  pageOf: string;
  previous: string;
  next: string;
}

export interface TablePaginationProps {
  /** Total number of rows across all pages. */
  total: number;
  /** Current page, 1-based. Out-of-range values are clamped. */
  page: number;
  pageSize: number;
  onPageChange: (page: number) => void;
  onPageSizeChange?: (pageSize: number) => void;
  pageSizeOptions?: number[];
  ariaLabel?: string;
  labels?: Partial<TablePaginationLabels>;
  className?: string;
}

/**
 * Shared table pagination: row-range summary, rows-per-page selector and
 * previous/next controls. Used by the Scans table and the Alerts & cases list.
 */
export default function TablePagination({
  total,
  page,
  pageSize,
  onPageChange,
  onPageSizeChange,
  pageSizeOptions = [10, 20, 30, 40, 50],
  ariaLabel,
  labels,
  className = "",
}: TablePaginationProps) {
  const { t } = useI18n();
  const copy: TablePaginationLabels = {
    perPage: labels?.perPage ?? t.ia.pagination.perPage,
    showing: labels?.showing ?? t.ia.pagination.showing,
    pageOf: labels?.pageOf ?? t.ia.pagination.pageOf,
    previous: labels?.previous ?? t.ia.pagination.previous,
    next: labels?.next ?? t.ia.pagination.next,
  };

  if (total <= 0) return null;

  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const safePage = Math.min(Math.max(1, page), totalPages);
  const from = (safePage - 1) * pageSize + 1;
  const to = Math.min(total, safePage * pageSize);

  return (
    <div
      className={`flex flex-wrap items-center justify-between gap-2 border-t border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 py-2.5 text-[11px] ${className}`}
    >
      <span className="font-semibold text-[var(--ui-ink-2)]" data-testid="table-pagination-summary">
        {copy.showing
          .replace("{from}", String(from))
          .replace("{to}", String(to))
          .replace("{total}", String(total))}
      </span>
      <div className="flex flex-wrap items-center gap-2">
        {onPageSizeChange && (
          <label className="inline-flex items-center gap-1.5 font-semibold text-[var(--ui-ink-2)]">
            {copy.perPage}
            <select
              value={pageSize}
              aria-label={copy.perPage}
              onChange={(event) => onPageSizeChange(Number(event.target.value))}
              className="rounded-[6px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2 py-1 text-[11px] font-semibold text-[var(--ui-text)] outline-none focus:border-deep-violet/40"
            >
              {pageSizeOptions.map((n) => (
                <option key={n} value={n}>
                  {n}
                </option>
              ))}
            </select>
          </label>
        )}
        <nav
          aria-label={ariaLabel ?? t.ia.pagination.ariaLabel}
          className="flex items-center gap-1.5"
        >
          <button
            type="button"
            onClick={() => onPageChange(safePage - 1)}
            disabled={safePage <= 1}
            className="rounded-[6px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2.5 py-1 font-semibold text-[var(--ui-text)] transition hover:bg-[var(--ui-sunken)] disabled:opacity-40"
          >
            {copy.previous}
          </button>
          <span className="font-semibold text-[var(--ui-ink-2)]">
            {copy.pageOf
              .replace("{page}", String(safePage))
              .replace("{pages}", String(totalPages))}
          </span>
          <button
            type="button"
            onClick={() => onPageChange(safePage + 1)}
            disabled={safePage >= totalPages}
            className="rounded-[6px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2.5 py-1 font-semibold text-[var(--ui-text)] transition hover:bg-[var(--ui-sunken)] disabled:opacity-40"
          >
            {copy.next}
          </button>
        </nav>
      </div>
    </div>
  );
}
