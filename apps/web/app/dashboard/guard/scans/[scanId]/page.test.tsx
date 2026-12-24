import type { ComponentProps } from "react";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const queries = vi.hoisted(() => ({ useQuery: vi.fn() }));

vi.mock("next/link", () => ({
  default: ({ href, children, ...props }: ComponentProps<"a">) => (
    <a href={String(href)} {...props}>{children}</a>
  ),
}));
vi.mock("next/navigation", () => ({
  useParams: () => ({ scanId: "scan-1" }),
}));
vi.mock("@tanstack/react-query", () => ({
  useQuery: queries.useQuery,
}));
vi.mock("@/lib/api-rag", () => ({ apiFetch: vi.fn() }));
vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ locale: "en", dir: "ltr" }),
}));

import GuardScanDetailPage from "./page";

const SCAN = {
  id: "scan-1",
  brand_id: "brand-1",
  brand_name: "Tamkeen HR",
  source: "manual",
  status: "ok",
  queries: 2,
  candidates: 39,
  alerts_created: 1,
  error: null,
  created_at: "2026-12-23T11:46:00Z",
  alerts: [
    {
      id: "alert-1",
      alert_type: "FAKE_LISTING",
      status: "OPEN",
      place_id: "ChIJ-fake-1",
      channel_id: null,
      guard_change_id: null,
      listing_name: "Tamkeen HR Clone",
      address: "Olaya, Riyadh",
      google_maps_uri: "https://maps.google.com/?cid=ChIJ-fake-1",
      report_url:
        "https://support.google.com/business/contact/business_redressal_form",
      detected_value: {
        name: "Tamkeen HR Clone",
        phone: "+966555555555",
        website: "https://scam.example",
        reasons: ["brand_name_match", "phone_not_official"],
      },
      expected_value: {
        official_names: ["Tamkeen HR"],
        official_phones: ["+966500000001"],
        official_websites: ["tamkeen.example"],
        official_place_ids: ["ChIJ-official-1"],
      },
      severity: "high",
      confidence: 0.95,
      source_keyword: "Tamkeen HR",
      first_seen_at: "2026-12-23T11:46:00Z",
      last_seen_at: "2026-12-23T11:46:00Z",
      notes: null,
    },
  ],
};

afterEach(() => {
  cleanup();
});

describe("Guard scan detail page", () => {
  it("shows scan metadata and full alert details", () => {
    queries.useQuery.mockReturnValue({
      data: SCAN,
      isPending: false,
      isError: false,
      refetch: vi.fn(),
    });
    render(<GuardScanDetailPage />);

    expect(screen.getByRole("heading", { name: "Scan details" })).toBeInTheDocument();
    expect(screen.getAllByText(/Tamkeen HR/).length).toBeGreaterThan(0);
    expect(screen.getByText("Completed")).toBeInTheDocument();
    expect(screen.getByText("Manual")).toBeInTheDocument();
    expect(screen.getByText("39")).toBeInTheDocument();
    expect(screen.getAllByText("Tamkeen HR Clone").length).toBeGreaterThan(0);
    expect(screen.getByText("+966555555555")).toBeInTheDocument();
    expect(screen.getByText("Phone is not an official number")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Open on Google Maps" }),
    ).toHaveAttribute(
      "href",
      "https://www.google.com/maps/place/?q=place_id:ChIJ-fake-1",
    );
    expect(
      screen.getByRole("link", { name: "Open Google report form" }),
    ).toHaveAttribute(
      "href",
      "https://support.google.com/business/contact/business_redressal_form",
    );
    expect(
      screen.getByRole("link", { name: /Back to Brand protection/ }),
    ).toHaveAttribute("href", "/dashboard/guard#brand-protection");
  });

  it("shows website scan metrics and impersonation evidence", () => {
    queries.useQuery.mockReturnValue({
      data: {
        ...SCAN,
        website_queries: 3,
        website_candidates: 5,
        website_error: "Partial website coverage: web_search_unavailable",
        website_review: [
          {
            host: "tamkeenblog.com",
            domain: "tamkeenblog.com",
            alert_type: "LOOKALIKE_DOMAIN",
            reason: "lookalike_evidence_too_weak",
            score: 35,
          },
          {
            host: "tamkeen-shadow.xyz",
            domain: "tamkeen-shadow.xyz",
            alert_type: "LOOKALIKE_DOMAIN",
            reason: "shadow_mode",
            score: 65,
          },
        ],
        alerts: [
          {
            ...SCAN.alerts[0],
            id: "web-alert-1",
            alert_type: "WEBSITE_IMPERSONATION",
            place_id: "web:tamkeen-login.xyz",
            listing_name: "Tamkeen HR - Secure Login",
            address: "tamkeen-login.xyz",
            google_maps_uri: null,
            website_url: "https://tamkeen-login.xyz/account",
            report_url:
              "https://safebrowsing.google.com/safebrowsing/report_phish/",
            detected_value: {
              domain: "tamkeen-login.xyz",
              url: "https://tamkeen-login.xyz/account",
              title: "Tamkeen HR - Secure Login",
              description: "Sign in to your Tamkeen HR account",
              signals: [
                "brand_in_domain",
                "login_form",
                "newly_registered_domain",
              ],
              fetch_status: "ok",
              registrar: "Example Registrar, Inc.",
              abuse_email: "abuse@example-registrar.example",
              domain_age_days: 12,
              web_risk_flagged: true,
              rules: [{ rule_id: "login_form", weight: 25 }],
              evidence: { rdap: { registrar: "Example Registrar, Inc." } },
            },
            expected_value: {
              official_domains: ["tamkeen.example"],
              approved_domains: ["partner.example"],
            },
            source_keyword: '"Tamkeen HR" login',
          },
        ],
      },
      isPending: false,
      isError: false,
      refetch: vi.fn(),
    });
    render(<GuardScanDetailPage />);

    expect(screen.getByText("Website queries")).toBeInTheDocument();
    expect(screen.getByText("Website candidates")).toBeInTheDocument();
    expect(
      screen.getByText(/Partial website coverage: web_search_unavailable/),
    ).toBeInTheDocument();
    expect(screen.getByText("Website evidence")).toBeInTheDocument();
    expect(
      screen.getByText("Page contains a login form or password field"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Domain was registered recently (under 90 days)"),
    ).toBeInTheDocument();
    expect(screen.getByText("Registrar")).toBeInTheDocument();
    expect(screen.getByText("Example Registrar, Inc.")).toBeInTheDocument();
    expect(screen.getByText("abuse@example-registrar.example")).toBeInTheDocument();
    expect(screen.getByText("Website candidates not alerted")).toBeInTheDocument();
    expect(screen.getByText("tamkeenblog.com")).toBeInTheDocument();
    expect(screen.getByText("Lookalike evidence too weak")).toBeInTheDocument();
    expect(screen.getByText("tamkeen-shadow.xyz")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Report guide" }),
    ).toHaveAttribute(
      "href",
      "/dashboard/guard/alerts/web-alert-1/report-guide",
    );
    expect(
      screen.getByRole("link", { name: "Open website" }),
    ).toHaveAttribute("href", "https://tamkeen-login.xyz/account");
    expect(
      screen.getByRole("link", { name: "Report to Google Safe Browsing" }),
    ).toHaveAttribute(
      "href",
      "https://safebrowsing.google.com/safebrowsing/report_phish/",
    );
    expect(screen.queryByRole("link", { name: "Open on Google Maps" })).not.toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Report guide" }),
    ).toHaveAttribute(
      "href",
      "/dashboard/guard/alerts/web-alert-1/report-guide",
    );
  });
});
