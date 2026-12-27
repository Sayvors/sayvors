import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import PlanRequiredCard from "./PlanRequiredCard";

describe("PlanRequiredCard", () => {
  it("renders the animated unlock cat on a locked card", () => {
    render(<PlanRequiredCard feature="benchmarking" />);

    const cat = screen.getByRole("img", {
      name: "A cat uses a coin to unlock a feature",
    });
    expect(cat).toHaveAttribute("src", "/sayvors-credits-cat.svg");
    expect(cat).toHaveAttribute("width", "260");
    expect(cat).toHaveAttribute("height", "306");
  });
});
