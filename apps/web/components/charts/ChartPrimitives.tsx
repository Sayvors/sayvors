"use client";

import type { ChartTick } from "@/lib/chart-scale";

/**
 * Shared chart chrome: axis, gridlines, tooltip, legend and empty state.
 *
 * The SVG primitives take pixel coordinates from the caller's own scale, while
 * the HTML axis takes tick ratios. Keeping the geometry in the chart avoids a
 * one-size-fits-all abstraction that would fight every different viewBox.
 */

export function ChartEmpty({
  label,
  hint,
  className = "h-40",
}: {
  label: string;
  hint?: string;
  className?: string;
}) {
  return (
    <div
      className={`flex flex-col items-center justify-center gap-1 rounded-[8px] border border-dashed border-[var(--ui-line)] bg-[var(--ui-surface)] px-3 text-center ${className}`}
    >
      <p className="text-[11px] font-semibold text-[var(--ui-ink-2)]">{label}</p>
      {hint ? (
        <p className="max-w-60 text-[10px] leading-snug text-[var(--ui-ink-2)]">{hint}</p>
      ) : null}
    </div>
  );
}

export function ChartYAxis({
  ticks,
  className = "h-40",
  top = 0,
  bottom = 0,
  format,
}: {
  ticks: ChartTick[];
  className?: string;
  /** Percentage of the container used by the plot's top/bottom padding. */
  top?: number;
  bottom?: number;
  format?: (value: number) => string;
}) {
  const span = Math.max(0, 100 - top - bottom);
  return (
    <div
      className={`pointer-events-none absolute left-0 top-0 w-7 text-[9px] font-medium text-[var(--ui-ink-2)] ${className}`}
      aria-hidden
    >
      {ticks.map((tick) => (
        <span
          key={tick.ratio}
          className="absolute right-0 -translate-y-1/2"
          style={{ top: `${top + (1 - tick.ratio) * span}%` }}
        >
          {format ? format(tick.value) : String(Math.round(tick.value))}
        </span>
      ))}
    </div>
  );
}

export type SvgAxisTick = { value: number; y: number };

export function SvgGridLines({
  ticks,
  x1,
  x2,
  className = "stroke-[var(--ui-line)]",
  stroke,
  opacity,
}: {
  ticks: SvgAxisTick[];
  x1: number;
  x2: number;
  className?: string;
  stroke?: string;
  opacity?: (tick: SvgAxisTick) => number;
}) {
  return (
    <>
      {ticks.map((tick) => (
        <line
          key={tick.y}
          x1={x1}
          x2={x2}
          y1={tick.y}
          y2={tick.y}
          className={className}
          stroke={stroke}
          strokeWidth="1"
          vectorEffect="non-scaling-stroke"
          strokeOpacity={opacity ? opacity(tick) : undefined}
        />
      ))}
    </>
  );
}

export function SvgYAxis({
  ticks,
  x,
  format,
  fill = "#5A5270",
  fontSize = 9,
  className,
}: {
  ticks: SvgAxisTick[];
  x: number;
  format?: (value: number) => string;
  fill?: string;
  fontSize?: number;
  className?: string;
}) {
  return (
    <>
      {ticks.map((tick) => (
        <text
          key={tick.y}
          x={x}
          y={tick.y + 3}
          textAnchor="end"
          fontSize={fontSize}
          fill={fill}
          className={className}
        >
          {format ? format(tick.value) : String(Math.round(tick.value))}
        </text>
      ))}
    </>
  );
}

export function ChartTooltip({
  left,
  title,
  rows,
  formatValue,
  className = "top-1",
}: {
  left: string;
  title: string;
  rows: Array<{ label: string; color: string; value: number }>;
  formatValue?: (value: number) => string;
  className?: string;
}) {
  return (
    <div
      className={`pointer-events-none absolute z-10 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2.5 py-1.5 shadow-[0_8px_20px_rgba(20,16,31,0.08)] ${className}`}
      style={{ left, transform: "translateX(-50%)" }}
    >
      <p className="text-[10px] font-semibold text-[var(--ui-text)]">{title}</p>
      {rows.map((row) => (
        <p key={row.label} className="flex items-center gap-1.5 text-[10px] text-[var(--ui-ink-2)]">
          <span className="h-1.5 w-1.5 rounded-full" style={{ background: row.color }} aria-hidden />
          {row.label}:{" "}
          <span className="font-semibold text-[var(--ui-text)]">
            {formatValue ? formatValue(row.value) : row.value}
          </span>
        </p>
      ))}
    </div>
  );
}

export function ChartLegend({
  items,
  className = "",
}: {
  items: Array<{ label: string; color: string }>;
  className?: string;
}) {
  return (
    <ul className={`flex flex-wrap gap-x-3 gap-y-1 ${className}`}>
      {items.map((item) => (
        <li key={item.label} className="flex items-center gap-1.5 text-[10px] text-[var(--ui-ink-2)]">
          <span className="h-1.5 w-1.5 rounded-full" style={{ background: item.color }} aria-hidden />
          {item.label}
        </li>
      ))}
    </ul>
  );
}
