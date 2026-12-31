import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import FilterBar from "./FilterBar";

afterEach(cleanup);

describe("FilterBar", () => {
  it("renders one labelled select per group and reports changes", () => {
    const onStatus = vi.fn();
    const onType = vi.fn();
    render(
      <FilterBar
        ariaLabel="Alert filters"
        groups={[
          {
            key: "status",
            label: "Status",
            value: "",
            onChange: onStatus,
            options: [
              { value: "", label: "All" },
              { value: "OPEN", label: "Open" },
            ],
          },
          {
            key: "type",
            label: "Type",
            value: "",
            onChange: onType,
            options: [
              { value: "", label: "All" },
              { value: "FAKE_LISTING", label: "Fake listing" },
            ],
          },
        ]}
      />,
    );

    expect(screen.getByRole("group", { name: "Alert filters" })).toBeInTheDocument();
    const status = screen.getByLabelText("Status");
    const type = screen.getByLabelText("Type");
    expect(Array.from((status as HTMLSelectElement).options).map((o) => o.value)).toEqual([
      "",
      "OPEN",
    ]);
    expect(Array.from((type as HTMLSelectElement).options).map((o) => o.value)).toEqual([
      "",
      "FAKE_LISTING",
    ]);

    fireEvent.change(status, { target: { value: "OPEN" } });
    expect(onStatus).toHaveBeenCalledWith("OPEN");
    fireEvent.change(type, { target: { value: "FAKE_LISTING" } });
    expect(onType).toHaveBeenCalledWith("FAKE_LISTING");
  });
});
