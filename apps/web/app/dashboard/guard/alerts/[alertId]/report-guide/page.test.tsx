import type { ComponentProps } from "react";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const queries = vi.hoisted(() => ({ useQuery: vi.fn() }));
const clipboard = vi.hoisted(() => ({ copyToClipboard: vi.fn() }));

vi.mock("next/link", () => ({
  default: ({ href, children, ...props }: ComponentProps<"a">) => (
    <a href={String(href)} {...props}>{children}</a>
  ),
}));
vi.mock("next/navigation", () => ({
  useParams: () => ({ alertId: "alert-1" }),
}));
vi.mock("@tanstack/react-query", () => ({
  useQuery: queries.useQuery,
}));
vi.mock("@/lib/api-rag", () => ({ apiFetch: vi.fn() }));
vi.mock("@/lib/clipboard", () => clipboard);
vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ locale: "en", dir: "ltr" }),
}));

import GuardReportGuidePage from "./page";

const GUIDE = {
  alert_id: "alert-1",
  alert_type: "FAKE_LISTING",
  brand_name: "Sayvors",
  listing_name: "Sayvors Riyadh clone",
  category: "Website",
  category_reason:
    "The website field on this listing is not one of your official domains. Choose Website and quote the listing website in the explanation.",
  form_url:
    "https://support.google.com/business/contact/business_redressal_form",
  maps_url: "https://www.google.com/maps/place/?q=place_id:ChIJ-fake-1",
  fields: [
    {
      key: "full_name",
      label: "Full name",
      value: "Test User",
      hint: "Use your own name, even if you are submitting for the business.",
      multiline: false,
      copyable: true,
    },
    {
      key: "contact_email",
      label: "Contact email address",
      value: "test@sayvors.com",
      hint: "Use an email address Google can contact you at.",
      multiline: false,
      copyable: true,
    },
    {
      key: "organisation",
      label: "Name of the entity or organisation that is getting impacted",
      value: "Sayvors",
      hint: "Use the exact brand/business name.",
      multiline: false,
      copyable: true,
    },
    {
      key: "public_url",
      label: "What is the public URL for the location",
      value: "https://www.google.com/maps/place/?q=place_id:ChIJ-fake-1",
      hint: "Paste this exact Google Maps URL into the location URL field.",
      multiline: false,
      copyable: true,
    },
    {
      key: "explanation",
      label: "Why you believe the content is malicious",
      value:
        'I am authorised to submit this complaint on behalf of Sayvors. This Google Maps listing is using our business name without permission.',
      hint: "Paste the full explanation.",
      multiline: true,
      copyable: true,
    },
  ],
  explanation:
    'I am authorised to submit this complaint on behalf of Sayvors. This Google Maps listing is using our business name without permission.',
  checklist: [
    "Open the Google Business Redressal Complaint Form.",
    'Under "Identify the content", choose "Website".',
  ],
  notes: [
    "Google says it cannot guarantee action or provide status updates after submission.",
  ],
};

beforeEach(() => {
  vi.clearAllMocks();
  clipboard.copyToClipboard.mockResolvedValue(true);
  queries.useQuery.mockReturnValue({
    data: GUIDE,
    isPending: false,
    isError: false,
    refetch: vi.fn(),
  });
});

afterEach(() => {
  cleanup();
});

describe("Guard report guide page", () => {
  it("shows the recommended category, copy-ready fields and Google form links", async () => {
    render(<GuardReportGuidePage />);

    expect(
      screen.getByRole("heading", { name: "Google report guide" }),
    ).toBeInTheDocument();
    expect(screen.getByText("Select this in Google's form")).toBeInTheDocument();
    expect(screen.getByText("Website")).toBeInTheDocument();
    expect(
      screen.getByText(/not one of your official domains/),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", {
        name: /Open Google Business Redressal Complaint Form/,
      }),
    ).toHaveAttribute(
      "href",
      "https://support.google.com/business/contact/business_redressal_form",
    );
    expect(
      screen.getByRole("link", { name: /Open the Google Maps listing/ }),
    ).toHaveAttribute(
      "href",
      "https://www.google.com/maps/place/?q=place_id:ChIJ-fake-1",
    );
    expect(screen.getByText("Test User")).toBeInTheDocument();
    expect(screen.getByText("test@sayvors.com")).toBeInTheDocument();
    expect(screen.getAllByText(/I am authorised to submit this complaint/).length)
      .toBeGreaterThan(0);
    expect(
      screen.getByText('Under "Identify the content", choose "Website".'),
    ).toBeInTheDocument();

    const copyButtons = screen.getAllByRole("button", { name: "Copy" });
    fireEvent.click(copyButtons[0]);
    await waitFor(() =>
      expect(clipboard.copyToClipboard).toHaveBeenCalledWith("Test User"),
    );
    expect(await screen.findByRole("status")).toHaveTextContent("Copied");
    expect(screen.getByRole("button", { name: "Copied" })).toBeInTheDocument();
  });

  it("shows website-specific guidance with Safe Browsing and registrar abuse links", () => {
    queries.useQuery.mockReturnValue({
      data: {
        ...GUIDE,
        alert_type: "WEBSITE_IMPERSONATION",
        category: "Website",
        category_reason:
          "This is a website impersonation alert, not a Google Maps listing. Use Google Safe Browsing and the domain registrar/host abuse contact instead of the Business Redressal Complaint Form.",
        form_url:
          "https://safebrowsing.google.com/safebrowsing/report_phish/",
        maps_url: null,
        fields: [
          {
            key: "domain",
            label: "Suspicious domain",
            value: "sayvors-login.xyz",
            hint: "The domain that uses your brand name without permission.",
            multiline: false,
            copyable: true,
          },
          {
            key: "registrar_lookup_url",
            label: "Find the registrar / abuse contact (ICANN Lookup)",
            value: "https://lookup.icann.org/en/lookup?q=sayvors-login.xyz",
            hint: "Look up the domain's registrar.",
            multiline: false,
            copyable: true,
          },
          {
            key: "abuse_report_en",
            label: "Abuse report message (English)",
            value:
              "Hello,\n\nWe are Sayvors. This website uses our brand name without permission.",
            hint: "Paste this into the registrar's abuse form/email.",
            multiline: true,
            copyable: true,
          },
          {
            key: "abuse_report_ar",
            label: "رسالة البلاغ للشركة المسجّلة / المستضيف (العربية)",
            value: "السلام عليكم،\n\nنحن Sayvors.",
            hint: "Arabic version of the same abuse report.",
            multiline: true,
            copyable: true,
          },
        ],
      },
      isPending: false,
      isError: false,
      refetch: vi.fn(),
    });
    render(<GuardReportGuidePage />);

    expect(
      screen.getByText("How to report this website"),
    ).toBeInTheDocument();
    expect(screen.getByText("Safe Browsing + Registrar abuse")).toBeInTheDocument();
    expect(
      screen.getByText(/not a Google Maps listing/),
    ).toBeInTheDocument();
    expect(
      screen.getAllByRole("link", { name: /Open Google Safe Browsing report/ })[0],
    ).toHaveAttribute(
      "href",
      "https://safebrowsing.google.com/safebrowsing/report_phish/",
    );
    expect(screen.queryByRole("link", { name: /Open the Google Maps listing/ })).not.toBeInTheDocument();
    expect(screen.getByText("sayvors-login.xyz")).toBeInTheDocument();
    expect(
      screen.getByText("https://lookup.icann.org/en/lookup?q=sayvors-login.xyz"),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/This website uses our brand name without permission/),
    ).toBeInTheDocument();
    expect(
      screen.getByText("رسالة البلاغ للشركة المسجّلة / المستضيف (العربية)"),
    ).toBeInTheDocument();
  });

  it("shows a load error with retry", () => {
    const refetch = vi.fn();
    queries.useQuery.mockReturnValue({
      data: undefined,
      isPending: false,
      isError: true,
      refetch,
    });
    render(<GuardReportGuidePage />);
    expect(screen.getByText(/Could not load this report guide/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(refetch).toHaveBeenCalled();
  });
});
