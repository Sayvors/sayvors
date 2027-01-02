/**
 * Convert the rollup's 24 UTC hourly buckets into Riyadh wall-clock hours.
 *
 * `channel_daily_metrics.by_hour_in` is stored in UTC (consistent with all
 * other daily rollups) and the messaging analytics card is shown to Saudi
 * businesses, so the hour axis is shifted at render time rather than changing
 * stored history. Asia/Riyadh is UTC+3 year-round with no DST; Intl resolves
 * the offset so a future timezone rule change does not require a code edit.
 */
export const RIYADH_TIME_ZONE = "Asia/Riyadh";

const RIYADH_HOUR = new Intl.DateTimeFormat("en-GB", {
  timeZone: RIYADH_TIME_ZONE,
  hour: "2-digit",
  hourCycle: "h23",
});

export function toRiyadhHours(utcHours: number[]): number[] {
  const local = new Array<number>(24).fill(0);
  // Use a fixed date: only the hour-of-day offset matters here.
  for (let hour = 0; hour < Math.min(24, utcHours.length); hour++) {
    const localHour = Number(RIYADH_HOUR.format(new Date(Date.UTC(2024, 0, 1, hour))));
    if (Number.isInteger(localHour) && localHour >= 0 && localHour < 24) {
      local[localHour] += utcHours[hour] || 0;
    }
  }
  return local;
}
