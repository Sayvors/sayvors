"use client";

import type { Dict } from "@/lib/i18n/en";

type IntelDict = Dict["reviews"]["intel"];

/**
 * Relative intensity buckets for the drivers heatmap. Thresholds are relative
 * to the busiest cell so a quiet tenant still gets a readable spread.
 */
export const HEAT_STEPS = [
  { label: "0", cls: "bg-[#F8F9FA] text-[#5F6368] ring-1 ring-[#E8EAED]" },
  { label: "few", cls: "bg-[#3D1D6E]/10 text-[#3D1D6E]" },
  { label: "some", cls: "bg-[#3D1D6E]/30 text-[#14101F]" },
  { label: "many", cls: "bg-[#B0338A] text-white" },
  { label: "most", cls: "bg-[#3D1D6E] text-white" },
] as const;

export function heatCell(value: number, max: number): { cls: string } {
  if (value <= 0) return { cls: HEAT_STEPS[0].cls };
  const ratio = max > 0 ? value / max : 0;
  if (ratio > 0.66) return { cls: HEAT_STEPS[4].cls };
  if (ratio > 0.33) return { cls: HEAT_STEPS[3].cls };
  if (ratio > 0.15) return { cls: HEAT_STEPS[2].cls };
  return { cls: HEAT_STEPS[1].cls };
}

/** One labelled colour swatch per bucket: the bubble itself carries no text. */
export default function HeatLegend({ copy }: { copy: IntelDict }) {
  const heatWord = (label: string) =>
    label === "0" ? label : copy.heat[label as keyof typeof copy.heat] ?? label;
  return (
    <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1.5 border-t border-[#E8EAED] pt-3 text-[11px] text-[#5F6368]">
      <span className="font-medium text-[#202124]">{copy.scale}</span>
      <span className="text-[#5F6368]">{copy.scaleHint}</span>
      <span className="flex items-center gap-1.5">
        {HEAT_STEPS.map((s) => (
          <span key={s.label} className="flex items-center gap-1">
            <span
              aria-hidden
              className={`h-5 w-5 shrink-0 rounded-full ${s.cls}`}
            />
            <span className="text-[#5F6368]">{heatWord(s.label)}</span>
          </span>
        ))}
      </span>
      <span className="text-[#B42318]">{copy.redNote}</span>
    </div>
  );
}
