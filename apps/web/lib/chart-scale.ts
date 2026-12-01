/** Pure chart-scale helpers shared by dashboard, analytics and benchmark charts. */

export type ChartTick = { value: number; ratio: number };

/** Round a chart ceiling up to a readable tick boundary. */
export function niceMax(value: number): number {
  const v = Math.max(0, value);
  if (v <= 5) return 5;
  const magnitude = Math.pow(10, Math.floor(Math.log10(v)));
  const step = magnitude / 2;
  return Math.ceil(v / step) * step;
}

/**
 * Evenly spaced ticks for a chart axis.
 *
 * `ratio` is the height fraction from the baseline (0) to the ceiling (1), so
 * callers can map it to their own pixel geometry without duplicating the math.
 */
export function axisTicks(max: number, divisions = 4, min = 0): ChartTick[] {
  const safeMax = Number.isFinite(max) ? Math.max(max, min) : min;
  const safeDivisions = Math.max(1, Math.floor(divisions));
  return Array.from({ length: safeDivisions + 1 }, (_, index) => {
    const ratio = index / safeDivisions;
    return { value: min + (safeMax - min) * ratio, ratio };
  });
}

/** Format an axis value compactly; keeps "2k" style labels for large counts. */
export function formatChartTick(value: number, locale?: string): string {
  if (value >= 1000) return `${Math.round(value / 1000)}k`;
  const rounded = Math.round(value * 10) / 10;
  if (locale) {
    return new Intl.NumberFormat(locale, { maximumFractionDigits: 1 }).format(rounded);
  }
  return String(rounded);
}

/** Clamp a tooltip anchor so it never leaves its chart card. */
export function chartTooltipLeft(ratio: number, minPx = 60): string {
  const percent = Math.min(100, Math.max(0, ratio * 100));
  return `min(max(${percent}%, ${minPx}px), calc(100% - ${minPx}px))`;
}
