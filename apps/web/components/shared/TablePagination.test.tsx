import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import ar from "@/lib/i18n/ar";
import en from "@/lib/i18n/en";

const state = vi.hoisted(() => ({ locale: "en" as "en" | "ar" }));

vi.mock("@/lib/i18n/I18nProvider", async () => {
  const enMod = await vi.importActual<typeof import("@/lib/i18n/en")>("@/lib/i18n/en");
  const arMod = await vi.importActual<typeof import("@/lib/i18n/ar")>("@/lib/i18n/ar");
  return {
    useI18n: () => ({
      locale: state.locale,
      t: state.locale === "ar" ? arMod.default : enMod.default,
    }),
  };
});

import TablePagination from "./TablePagination";

afterEach(() => {
  cleanup();
  state.locale = "en";
});

describe("TablePagination", () => {
  it("shows the range, page selector and navigates", () => {
    const onPageChange = vi.fn();
    const onPageSizeChange = vi.fn();
    render(
      <TablePagination
        total={42}
        page={2}
        pageSize={10}
        onPageChange={onPageChange}
        onPageSizeChange={onPageSizeChange}
      />,
    );

    expect(screen.getByTestId("table-pagination-summary")).toHaveTextContent(
      en.ia.pagination.showing.replace("{from}", "11").replace("{to}", "20").replace("{total}", "42"),
    );
    expect(screen.getByText("Page 2 of 5")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Previous" }));
    expect(onPageChange).toHaveBeenCalledWith(1);
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(onPageChange).toHaveBeenCalledWith(3);

    const size = screen.getByLabelText("Rows per page");
    expect(Array.from((size as HTMLSelectElement).options).map((o) => o.value)).toEqual([
      "10",
      "20",
      "30",
      "40",
      "50",
    ]);
    fireEvent.change(size, { target: { value: "30" } });
    expect(onPageSizeChange).toHaveBeenCalledWith(30);
  });

  it("clamps out-of-range pages and disables controls at the bounds", () => {
    const onPageChange = vi.fn();
    render(
      <TablePagination total={5} page={99} pageSize={10} onPageChange={onPageChange} />,
    );
    expect(screen.getByTestId("table-pagination-summary")).toHaveTextContent("Showing 1–5 of 5");
    expect(screen.getByText("Page 1 of 1")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Previous" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Next" })).toBeDisabled();
  });

  it("renders nothing when there are no rows", () => {
    const { container } = render(
      <TablePagination total={0} page={1} pageSize={10} onPageChange={vi.fn()} />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it("uses Arabic labels and custom aria label", () => {
    state.locale = "ar";
    render(
      <TablePagination
        total={12}
        page={1}
        pageSize={10}
        onPageChange={vi.fn()}
        ariaLabel="صفحات الفواتير"
      />,
    );
    expect(screen.getByTestId("table-pagination-summary")).toHaveTextContent(
      ar.ia.pagination.showing.replace("{from}", "1").replace("{to}", "10").replace("{total}", "12"),
    );
    expect(screen.getByText("صفحة 1 من 2")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "السابق" })).toBeDisabled();
    expect(screen.getByRole("navigation", { name: "صفحات الفواتير" })).toBeInTheDocument();
  });
});
