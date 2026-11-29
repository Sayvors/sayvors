"use client";

import type { ChartSlice } from "@/lib/dashboard-charts";
import { niceMax } from "@/lib/dashboard-charts";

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

function formatTick(value: number): string {
  if (value >= 1000) return `${Math.round(value / 1000)}k`;
  return String(Math.round(value * 10) / 10);
}

function shortLabel(name: string): string {
  return name.length > 10 ? `${name.slice(0, 9)}…` : name;
}

/** Vertical bar chart with a real axis, ticks and value labels. */
export function VerticalBars({
  items,
  title,
  emptyLabel,
  colors,
  color = "#3D1D6E",
  large = false,
}: {
  items: BarItem[];
  title: string;
  emptyLabel: string;
  colors?: readonly string[];
  color?: string;
  large?: boolean;
}) {
  const bars = [...items].sort((a, b) => b.value - a.value).slice(0, 6);
  if (bars.length === 0) {
    return <p className="mt-3 text-[11px] text-ink/40 dark:text-fog/40">{emptyLabel}</p>;
  }

  const width = 340;
  const height = 180;
  const left = 36;
  const right = 10;
  const top = 26;
  const bottom = 46;
  const plotWidth = width - left - right;
  const plotHeight = height - top - bottom;
  const ceiling = niceMax(Math.max(...bars.map((bar) => bar.value), 0));
  const step = plotWidth / bars.length;
  const barWidth = Math.min(34, step * 0.62);
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((ratio) => ratio * ceiling);
  const rotate = bars.length > 4;

  return (
    <svg
      viewBox={`0 0 ${width} ${height}`}
      className={`mt-2 w-full ${large ? "h-80" : "h-44"}`}
      role="img"
      aria-label={`${title}: ${bars.map((bar) => `${bar.name} ${bar.value}`).join(", ")}`}
    >
      <title>{title}</title>
      {ticks.map((tick) => {
        const y = top + plotHeight - (tick / ceiling) * plotHeight;
        return (
          <g key={tick}>
            <line
              x1={left}
              x2={width - right}
              y1={y}
              y2={y}
              stroke="currentColor"
              strokeOpacity={tick === 0 ? 0.35 : 0.1}
              className="text-ink dark:text-fog"
            />
            <text
              x={left - 6}
              y={y + 3}
              textAnchor="end"
              fill="currentColor"
              className="text-[9px] text-ink/45 dark:text-fog/45"
            >
              {formatTick(tick)}
            </text>
          </g>
        );
      })}
      {bars.map((bar, index) => {
        const barHeight = Math.max(1, (bar.value / ceiling) * plotHeight);
        const x = left + index * step + (step - barWidth) / 2;
        const y = top + plotHeight - barHeight;
        const cx = x + barWidth / 2;
        return (
          <g key={bar.id}>
            <title>{`${bar.name}: ${bar.value}`}</title>
            <rect
              x={x}
              y={y}
              width={barWidth}
              height={barHeight}
              rx={2}
              fill={colors?.[index] ?? color}
              stroke="currentColor"
              strokeOpacity={0.45}
              strokeWidth={0.8}
              className="text-ink dark:text-fog"
            />
            <text
              x={cx}
              y={y - 5}
              textAnchor="middle"
              fill="currentColor"
              className="text-[10px] font-bold text-ink/70 dark:text-fog/70"
            >
              {bar.value}
            </text>
            <text
              x={cx}
              y={height - 14}
              textAnchor={rotate ? "end" : "middle"}
              transform={rotate ? `rotate(-30 ${cx} ${height - 14})` : undefined}
              fill="currentColor"
              className="text-[9px] text-ink/50 dark:text-fog/50"
            >
              {shortLabel(bar.name)}
            </text>
          </g>
        );
      })}
    </svg>
  );
}

/** Donut with a readable legend and percentages. */
export function Donut({
  slices,
  title,
  centerValue,
  centerLabel,
  large = false,
}: {
  slices: ChartSlice[];
  title: string;
  centerValue: string;
  centerLabel: string;
  large?: boolean;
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
      strokeWidth={18}
      strokeDasharray={`${length} ${circumference - length}`}
      strokeDashoffset={-offset}
      transform="rotate(-90 60 60)"
    />
  ));

  return (
    <div className={`mt-2 flex items-center ${large ? "gap-10" : "gap-4"}`} role="img" aria-label={title}>
      <svg viewBox="0 0 120 120" className={large ? "h-64 w-64 shrink-0" : "h-32 w-32 shrink-0"}>
        <title>{title}</title>
        <circle
          cx={60}
          cy={60}
          r={radius}
          fill="none"
          stroke="currentColor"
          strokeWidth={18}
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
      <ul className="min-w-0 flex-1 space-y-1.5">
        {slices.slice(0, 6).map((slice) => (
          <li key={slice.id} className={`flex items-center gap-2 ${large ? "text-[13px]" : "text-[10.5px]"}`}>
            <span
              className="h-2.5 w-2.5 shrink-0 rounded-full"
              style={{ backgroundColor: slice.color }}
            />
            <span
              className="min-w-0 flex-1 truncate text-ink/60 dark:text-fog/60"
              title={slice.name}
            >
              {slice.name}
            </span>
            <span className="font-semibold tabular-nums text-ink/75 dark:text-fog/75">
              {slice.value}
            </span>
            <span className="w-9 text-end tabular-nums text-ink/40 dark:text-fog/40">
              {Math.round(slice.share)}%
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Line chart with ordered points, gridlines and axis labels. */
export function LineChart({
  points,
  title,
  color,
  max,
  large = false,
}: {
  points: { label: string; value: number }[];
  title: string;
  color: string;
  max?: number;
  large?: boolean;
}) {
  if (points.length === 0) {
    return <p className="mt-3 text-[11px] text-ink/40 dark:text-fog/40">{title}</p>;
  }
  const width = 340;
  const height = 140;
  const left = 30;
  const right = 8;
  const top = 14;
  const bottom = 26;
  const plotWidth = width - left - right;
  const plotHeight = height - top - bottom;
  const ceiling = niceMax(max ?? Math.max(...points.map((point) => point.value), 0));
  const x = (index: number) =>
    left + (points.length === 1 ? plotWidth / 2 : (index / (points.length - 1)) * plotWidth);
  const y = (value: number) => top + plotHeight - (value / ceiling) * plotHeight;
  const line = points
    .map((point, index) => `${index === 0 ? "M" : "L"}${x(index).toFixed(1)} ${y(point.value).toFixed(1)}`)
    .join(" ");
  const area = `${line} L${x(points.length - 1).toFixed(1)} ${top + plotHeight} L${x(0).toFixed(1)} ${top + plotHeight} Z`;
  const ticks = [0, ceiling / 2, ceiling];

  return (
    <svg
      viewBox={`0 0 ${width} ${height}`}
      className={`mt-2 w-full ${large ? "h-72" : "h-32"}`}
      role="img"
      aria-label={`${title}: ${points.length} points, last ${points[points.length - 1].value}`}
    >
      <title>{title}</title>
      {ticks.map((tick) => {
        const ty = y(tick);
        return (
          <g key={tick}>
            <line
              x1={left}
              x2={width - right}
              y1={ty}
              y2={ty}
              stroke="currentColor"
              strokeOpacity={tick === 0 ? 0.35 : 0.1}
              className="text-ink dark:text-fog"
            />
            <text
              x={left - 6}
              y={ty + 3}
              textAnchor="end"
              fill="currentColor"
              className="text-[9px] text-ink/45 dark:text-fog/45"
            >
              {formatTick(tick)}
            </text>
          </g>
        );
      })}
      <path d={area} fill={color} opacity={0.12} />
      <path d={line} fill="none" stroke={color} strokeWidth={2} strokeLinejoin="round" />
      {points.map((point, index) => (
        <circle
          key={`${point.label}-${index}`}
          cx={x(index)}
          cy={y(point.value)}
          r={2.5}
          fill={color}
        />
      ))}
      <text
        x={left}
        y={height - 8}
        fill="currentColor"
        className="text-[9px] text-ink/45 dark:text-fog/45"
      >
        {points[0].label}
      </text>
      <text
        x={width - right}
        y={height - 8}
        textAnchor="end"
        fill="currentColor"
        className="text-[9px] text-ink/45 dark:text-fog/45"
      >
        {points[points.length - 1].label}
      </text>
    </svg>
  );
}
