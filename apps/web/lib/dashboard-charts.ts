/** Pure helpers for the small dashboard charts. No React, no DOM. */

export { niceMax } from "./chart-scale";

export type ChartMetric = "rating" | "reviews";

export interface LocationDatum {
  id: string;
  name: string;
  reviews: number | null;
  rating: number | null;
}

export interface ChartSlice {
  id: string;
  name: string;
  value: number;
  share: number;
  color: string;
}

export const CHART_COLORS = [
  "#3D1D6E", // Deep Violet
  "#B0338A", // Magenta
  "#FF4F6E", // Coral
  "#D97706", // Amber
  "#059669", // Emerald
  "#0284C7", // Sky
] as const;

export function metricValue(row: LocationDatum, metric: ChartMetric): number {
  const value = metric === "rating" ? row.rating : row.reviews;
  return Number.isFinite(value) ? Math.max(0, Number(value)) : 0;
}

export function chartSlices(
  rows: LocationDatum[],
  metric: ChartMetric,
  colors: readonly string[] = CHART_COLORS,
): ChartSlice[] {
  const values = rows.map((row) => metricValue(row, metric));
  const total = values.reduce((sum, value) => sum + value, 0);
  return rows.map((row, index) => {
    const value = values[index];
    return {
      id: row.id,
      name: row.name,
      value,
      share: total > 0 ? (value / total) * 100 : 0,
      color: colors[index % colors.length],
    };
  });
}

export function barValues(rows: LocationDatum[], metric: ChartMetric) {
  return rows.map((row) => ({
    id: row.id,
    name: row.name,
    value: metricValue(row, metric),
  }));
}
