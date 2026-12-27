let rtfAr: Intl.RelativeTimeFormat | null = null;

/** "just now" / "5m ago" / "3h ago" / "12d ago" for sync labels. */
export function timeAgo(
  iso: string | null | undefined,
  locale?: string,
): string | null {
  if (!iso) return null;
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return null;
  const mins = Math.max(0, Math.round((Date.now() - then) / 60000));
  if (locale?.startsWith("ar")) {
    if (mins < 1) return "الآن";
    rtfAr ??= new Intl.RelativeTimeFormat("ar", { numeric: "auto" });
    if (mins < 60) return rtfAr.format(-mins, "minute");
    const hours = Math.floor(mins / 60);
    if (hours < 24) return rtfAr.format(-hours, "hour");
    return rtfAr.format(-Math.floor(hours / 24), "day");
  }
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours}h ago`;
  return `${Math.floor(hours / 24)}d ago`;
}
