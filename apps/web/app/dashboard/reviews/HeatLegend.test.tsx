import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import ar from "@/lib/i18n/ar";
import en from "@/lib/i18n/en";
import HeatLegend, { HEAT_STEPS, heatCell } from "./HeatLegend";

afterEach(() => cleanup());

describe("HeatLegend", () => {
  it("prints one label beside each empty colour bubble (EN and AR)", () => {
    for (const dict of [en, ar]) {
      const copy = dict.reviews.intel;
      const { container } = render(<HeatLegend copy={copy} />);
      const bubbles = container.querySelectorAll("[aria-hidden]");
      expect(bubbles).toHaveLength(HEAT_STEPS.length);
      for (const bubble of bubbles) {
        expect(bubble.textContent).toBe("");
      }
      for (const step of HEAT_STEPS) {
        const expected =
          step.label === "0" ? "0" : copy.heat[step.label as keyof typeof copy.heat];
        expect(screen.getAllByText(expected)).toHaveLength(1);
      }
      cleanup();
    }
  });

  it("maps relative intensity to the heat steps", () => {
    expect(heatCell(0, 10).cls).toBe(HEAT_STEPS[0].cls);
    expect(heatCell(1, 10).cls).toBe(HEAT_STEPS[1].cls);
    expect(heatCell(2, 10).cls).toBe(HEAT_STEPS[2].cls);
    expect(heatCell(5, 10).cls).toBe(HEAT_STEPS[3].cls);
    expect(heatCell(8, 10).cls).toBe(HEAT_STEPS[4].cls);
  });
});
