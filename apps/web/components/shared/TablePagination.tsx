"use client";

import { useState, type FormEvent } from "react";
import { useI18n } from "@/lib/i18n/I18nProvider";

export interface TablePaginationLabels {
  perPage: string;
  showing: string;
  pageOf: string;
  first: string;
  previous: string;
  next: string;
  last: string;
  jump: string;
  go: string;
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

const PAGE_WINDOW = 5;
const PAGE_BUTTON_CLASS =
  "min-w-7 rounded-[6px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2 py-1 text-center font-semibold text-[var(--ui-text)] transition hover:bg-[var(--ui-sunken)] disabled:opacity-40";
const ACTIVE_PAGE_CLASS =
  "border-deep-violet/40 bg-deep-violet/[0.08] text-deep-violet dark:border-violet-soft/40 dark:bg-violet-soft/10";

/**
 * Shared table pagination: range summary, rows-per-page selector, first/prev,
 * a moving window of page numbers, next/last, and a bounded jump-to-page form.
 * The window follows the active page so deep pages stay reachable on long lists.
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
  const [jumpValue, setJumpValue] = useState("");
  const copy: TablePaginationLabels = {
    perPage: labels?.perPage ?? t.ia.pagination.perPage,
    showing: labels?.showing ?? t.ia.pagination.showing,
    pageOf: labels?.pageOf ?? t.ia.pagination.pageOf,
    first: labels?.first ?? t.ia.pagination.first,
    previous: labels?.previous ?? t.ia.pagination.previous,
    next: labels?.next ?? t.ia.pagination.next,
    last: labels?.last ?? t.ia.pagination.last,
    jump: labels?.jump ?? t.ia.pagination.jump,
    go: labels?.go ?? t.ia.pagination.go,
  };

  if (total <= 0) return null;

  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  const safePage = Math.min(Math.max(1, page), totalPages);
  const from = (safePage - 1) * pageSize + 1;
  const to = Math.min(total, safePage * pageSize);
  const windowStart = Math.max(
    1,
    Math.min(safePage - Math.floor(PAGE_WINDOW / 2), totalPages - PAGE_WINDOW + 1),
  );
  const pageNumbers = Array.from(
    { length: Math.min(PAGE_WINDOW, totalPages) },
    (_, index) => windowStart + index,
  );

  const submitJump = (event: FormEvent) => {
    event.preventDefault();
    const raw = Number(jumpValue);
    if (!jumpValue.trim() || !Number.isFinite(raw)) return;
    const target = Math.min(Math.max(1, Math.trunc(raw)), totalPages);
    setJumpValue("");
    if (target !== safePage) onPageChange(target);
  };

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
          className="flex flex-wrap items-center gap-1"
        >
          <button
            type="button"
            aria-label={copy.first}
            onClick={() => onPageChange(1)}
            disabled={safePage <= 1}
            className={PAGE_BUTTON_CLASS}
          >
            «
          </button>
          <button
            type="button"
            onClick={() => onPageChange(safePage - 1)}
            disabled={safePage <= 1}
            className={PAGE_BUTTON_CLASS}
          >
            {copy.previous}
          </button>
          {pageNumbers.map((n) => (
            <button
              key={n}
              type="button"
              onClick={() => onPageChange(n)}
              aria-current={n === safePage ? "page" : undefined}
              aria-label={copy.pageOf
                .replace("{page}", String(n))
                .replace("{pages}", String(totalPages))}
              className={`${PAGE_BUTTON_CLASS} ${n === safePage ? ACTIVE_PAGE_CLASS : ""}`}
            >
              {n}
            </button>
          ))}
          <button
            type="button"
            onClick={() => onPageChange(safePage + 1)}
            disabled={safePage >= totalPages}
            className={PAGE_BUTTON_CLASS}
          >
            {copy.next}
          </button>
          <button
            type="button"
            aria-label={copy.last}
            onClick={() => onPageChange(totalPages)}
            disabled={safePage >= totalPages}
            className={PAGE_BUTTON_CLASS}
          >
            »
          </button>
        </nav>
        <span className="font-semibold text-[var(--ui-ink-2)]">
          {copy.pageOf
            .replace("{page}", String(safePage))
            .replace("{pages}", String(totalPages))}
        </span>
        {totalPages > PAGE_WINDOW && (
          <form onSubmit={submitJump} className="inline-flex items-center gap-1">
            <input
              type="number"
              min={1}
              max={totalPages}
              value={jumpValue}
              onChange={(event) => setJumpValue(event.target.value)}
              aria-label={copy.jump}
              placeholder={String(safePage)}
              className="w-14 rounded-[6px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-1.5 py-1 text-center font-semibold text-[var(--ui-text)] outline-none focus:border-deep-violet/40"
            />
            <button
              type="submit"
              className="rounded-[6px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2 py-1 font-semibold text-[var(--ui-text)] transition hover:bg-[var(--ui-sunken)]"
            >
              {copy.go}
            </button>
          </form>
        )}
      </div>
    </div>
  );
}
