"use client";

/** Small affordance that opens the focused chart dialog. */
export default function ExpandChartButton({
  label,
  onClick,
}: {
  label: string;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={label}
      title={label}
      className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-ink/40 outline-none transition hover:bg-ink/[0.06] hover:text-deep-violet focus-visible:ring-2 focus-visible:ring-deep-violet/40 dark:text-fog/40 dark:hover:bg-fog/[0.08]"
    >
      <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" aria-hidden className="h-3.5 w-3.5">
        <path d="M9 2h5v5M14 2L8 8M7 14H2V9M2 14l6-6" />
      </svg>
    </button>
  );
}
