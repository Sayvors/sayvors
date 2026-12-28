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

  it("labels a pilot feature without an upgrade button or cat", () => {
    render(<PlanRequiredCard feature="leads" />);

    expect(screen.getByText("In pilot")).toBeInTheDocument();
    expect(screen.getByText("Lead pipeline")).toBeInTheDocument();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
    expect(screen.queryByRole("img")).not.toBeInTheDocument();
    expect(screen.getByRole("status")).toHaveAttribute("data-pilot-feature", "true");
  });
});
