"use client";

export interface FilterOption {
  value: string;
  label: string;
}

export interface FilterGroup {
  key: string;
  label: string;
  value: string;
  options: FilterOption[];
  onChange: (value: string) => void;
}

/**
 * Shared compact filter bar (one labelled select per filter group). Callers own
 * the option lists and labels so the same control works on any list/table.
 */
export default function FilterBar({
  groups,
  ariaLabel,
  className = "",
}: {
  groups: FilterGroup[];
  ariaLabel?: string;
  className?: string;
}) {
  return (
    <div
      role="group"
      aria-label={ariaLabel}
      className={`flex flex-wrap items-end gap-2 ${className}`}
    >
      {groups.map((group) => (
        <label
          key={group.key}
          className="flex flex-col gap-1 text-[10.5px] font-bold uppercase tracking-[0.06em] text-[var(--ui-ink-2)]"
        >
          {group.label}
          <select
            aria-label={group.label}
            value={group.value}
            onChange={(event) => group.onChange(event.target.value)}
            className="h-8 min-w-[160px] rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2.5 text-[11.5px] font-semibold normal-case tracking-normal text-[var(--ui-text)] outline-none focus:border-deep-violet/40"
          >
            {group.options.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
      ))}
    </div>
  );
}
