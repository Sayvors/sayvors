import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import NewFeatureBanner from "./NewFeatureBanner";

beforeEach(() => {
  window.localStorage.clear();
});

describe("NewFeatureBanner", () => {
  it("stays dismissed after a remount", () => {
    const first = render(<NewFeatureBanner id="f1" title="Focused keywords" />);
    expect(screen.getByText("Focused keywords")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /dismiss/i }));
    expect(screen.queryByText("Focused keywords")).not.toBeInTheDocument();

    first.unmount();
    render(<NewFeatureBanner id="f1" title="Focused keywords" />);
    expect(screen.queryByText("Focused keywords")).not.toBeInTheDocument();
  });

  it("announces a different feature independently", () => {
    window.localStorage.setItem("sayvors.feature-seen:f1", "1");

    render(<NewFeatureBanner id="f2" title="New compare" href="/dashboard/benchmark/compare" linkLabel="Try it" />);

    expect(screen.getByText("New compare")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /try it/i })).toHaveAttribute(
      "href",
      "/dashboard/benchmark/compare",
    );
  });
});
