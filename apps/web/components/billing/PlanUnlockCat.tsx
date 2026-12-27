"use client";

import { useI18n } from "@/lib/i18n/I18nProvider";

const WIDTH_CLASS = {
  sm: "w-[120px]",
  md: "w-[190px]",
  lg: "w-[220px]",
} as const;

/**
 * Animated cat-with-coin artwork shared by every plan lock (inline card,
 * page gate, and entitlement dialog). The intrinsic width/height keep the
 * 260x306 aspect ratio while the wrapper caps the rendered size so compact
 * locks do not blow out their surrounding layout.
 */
export default function PlanUnlockCat({
  size = "md",
}: {
  size?: keyof typeof WIDTH_CLASS;
}) {
  const { t } = useI18n();
  return (
    <div className={`mx-auto max-w-full shrink-0 ${WIDTH_CLASS[size]}`}>
      <img
        src="/sayvors-credits-cat.svg"
        width={260}
        height={306}
        style={{ maxWidth: "100%", height: "auto" }}
        alt={t.dashboard.plans.unlockCatAlt}
        className="block select-none"
        draggable={false}
      />
    </div>
  );
}
