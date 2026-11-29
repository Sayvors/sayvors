"use client";

import type { ChartSlice } from "@/lib/dashboard-charts";

export interface BarItem {
  id: string;
  name: string;
  value: number;
}

interface Arc {
  slice: ChartSlice;
  length: number;
  offset: number;
}

function donutArcs(slices: ChartSlice[], circumference: number): Arc[] {
  let offset = 0;
  return slices
    .filter((slice) => slice.share > 0)
    .map((slice) => {
      const length = (slice.share / 100) * circumference;
      const arc = { slice, length, offset };
      offset += length;
      return arc;
    });
}

export function VerticalBars({
  items,
  color,
  colors,
  ariaLabel,
  emptyLabel,
  max,
}: {
  items: BarItem[];
  color: string;
  colors?: readonly string[];
  ariaLabel: string;
  emptyLabel: string;
  max?: number;
}) {
  if (items.length === 0) {
    return <p className="mt-3 text-[11px] text-ink/40 dark:text-fog/40">{emptyLabel}</p>;
  }
  const ceiling = max ?? Math.max(...items.map((item) => item.value), 1);
  return (
    <div className="mt-3 flex h-28 items-end gap-2" role="img" aria-label={ariaLabel}>
      {items.slice(0, 5).map((item, index) => (
        <div
          key={item.id}
          className="flex h-full min-w-0 flex-1 flex-col items-center justify-end gap-1"
        >
          <span className="text-[9px] font-bold tabular-nums text-ink/65 dark:text-fog/65">
            {item.value}
          </span>
          <div className="flex h-14 w-full items-end rounded-[3px] bg-ink/[0.05] dark:bg-fog/[0.07]">
            <div
              className="w-full rounded-t-[3px]"
              style={{
                height: `${Math.max(4, (item.value / ceiling) * 100)}%`,
                backgroundColor: colors?.[index] ?? color,
              }}
            />
          </div>
          <span
            className="w-full truncate text-center text-[9px] text-ink/45 dark:text-fog/45"
            title={item.name}
          >
            {item.name}
          </span>
        </div>
      ))}
    </div>
  );
}

export function Donut({
  slices,
  centerValue,
  centerLabel,
  ariaLabel,
}: {
  slices: ChartSlice[];
  centerValue: string;
  centerLabel: string;
  ariaLabel: string;
}) {
  const radius = 42;
  const circumference = 2 * Math.PI * radius;
  const arcs = donutArcs(slices, circumference).map(({ slice, length, offset }) => (
    <circle
      key={slice.id}
      cx={60}
      cy={60}
      r={radius}
      fill="none"
      stroke={slice.color}
      strokeWidth={16}
      strokeDasharray={`${length} ${circumference - length}`}
      strokeDashoffset={-offset}
      transform="rotate(-90 60 60)"
    />
  ));

  return (
    <div className="mt-2 flex items-center gap-3">
      <svg
        viewBox="0 0 120 120"
        className="h-24 w-24 shrink-0"
        role="img"
        aria-label={ariaLabel}
      >
        <circle
          cx={60}
          cy={60}
          r={radius}
          fill="none"
          stroke="currentColor"
          strokeWidth={16}
          className="text-ink/[0.06] dark:text-fog/[0.08]"
        />
        {arcs}
        <text
          x={60}
          y={57}
          textAnchor="middle"
          fill="currentColor"
          className="text-[16px] font-bold text-ink dark:text-fog"
        >
          {centerValue}
        </text>
        <text
          x={60}
          y={72}
          textAnchor="middle"
          fill="currentColor"
          className="text-[8px] text-ink/45 dark:text-fog/45"
        >
          {centerLabel}
        </text>
      </svg>
      <ul className="min-w-0 flex-1 space-y-1">
        {slices.slice(0, 5).map((slice) => (
          <li key={slice.id} className="flex items-center gap-1.5 text-[10px]">
            <span
              className="h-2 w-2 shrink-0 rounded-full"
              style={{ backgroundColor: slice.color }}
            />
            <span
              className="min-w-0 flex-1 truncate text-ink/55 dark:text-fog/55"
              title={slice.name}
            >
              {slice.name}
            </span>
            <span className="font-semibold tabular-nums text-ink/70 dark:text-fog/70">
              {slice.value}
            </span>
            <span className="tabular-nums text-ink/35 dark:text-fog/35">
              {Math.round(slice.share)}%
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}
