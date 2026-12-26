import type { ComponentProps } from "react";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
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

  it("shows the bounded candidate log with verdicts and filters", () => {
    queries.useQuery.mockReturnValue({
      data: {
        ...SCAN,
        candidate_log: {
          locations: [
            {
              kind: "location",
              verdict: "official",
              reason: "matches_official_branch",
              place_id: "ChIJ-official-1",
              name: "Tamkeen HR Official Branch",
            },
            {
              kind: "location",
              verdict: "alert",
              alert_type: "FAKE_LISTING",
              alert_status: "created",
              place_id: "ChIJ-fake-9",
              name: "Tamkeen HR Riyadh Branch X",
              reasons: ["brand_name_match", "phone_not_official"],
            },
          ],
          websites: [
            {
              kind: "website",
              verdict: "summary",
              permutations_generated: 187,
              permutations_resolved: 12,
              official_subdomains_checked: 5,
              search_queries: 3,
              ct_queries: 2,
            },
            {
              kind: "website",
              verdict: "suppressed",
              reason: "unverified_typo_domain",
              host: "syvors.com",
              domain: "syvors.com",
              score: 35,
              fetch_status: "unreachable",
              fetch_error: "TimeoutError: timed out",
              sources: ["permutation"],
            },
            {
              kind: "website",
              verdict: "official",
              reason: "official_domain",
              host: "tamkeen.example",
              domain: "tamkeen.example",
            },
          ],
          truncated: { locations: false, websites: true },
        },
      },
      isPending: false,
      isError: false,
      refetch: vi.fn(),
    });
    render(<GuardScanDetailPage />);

    expect(screen.getByText("All candidates checked")).toBeInTheDocument();
    expect(screen.getByText(/187 permutations/)).toBeInTheDocument();
    expect(screen.getByText(/12 registered/)).toBeInTheDocument();
    expect(screen.getByText(/5 official subdomains/)).toBeInTheDocument();
    expect(screen.getByText("Tamkeen HR Official Branch")).toBeInTheDocument();
    expect(screen.getByText("syvors.com")).toBeInTheDocument();
    expect(
      screen.getByText("Typo lookalike unverified (unreachable, no extra evidence)"),
    ).toBeInTheDocument();
    expect(screen.getByText("TimeoutError: timed out")).toBeInTheDocument();
    expect(
      screen.getByText("Some rows were omitted at the per-scan cap."),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Suppressed/ }));
    expect(screen.queryByText("Tamkeen HR Official Branch")).not.toBeInTheDocument();
    expect(screen.queryByText("Tamkeen HR Riyadh Branch X")).not.toBeInTheDocument();
    expect(screen.getByText("syvors.com")).toBeInTheDocument();
  });

  it("shows media counters, warning, candidate log and photo evidence", () => {
    queries.useQuery.mockReturnValue({
      data: {
        ...SCAN,
        media_checked: 2,
        media_baselined: 3,
        media_flagged: 1,
        media_error: "Shadow mode: 0 media finding(s) recorded but not alerted.",
        alerts: [
          {
            ...SCAN.alerts[0],
            id: "media-alert-1",
            alert_type: "SUSPICIOUS_MEDIA",
            place_id: "media:row-1",
            listing_name: "Tamkeen HR Riyadh",
            channel_id: "ch-1",
            detected_value: {
              media_source: "review",
              media_kind: "image",
              branch_place_id: "ChIJ-official-1",
              branch_name: "Tamkeen HR Riyadh",
              review_rating: 1,
              categories: ["spam_contact"],
              category_labels: ["Spam / contact solicitation"],
              confidence: 0.82,
              summary: "Contact details were found in the attached review text.",
              reasons: ["A phone number is present in the attached review text."],
              content_sha256: "b".repeat(64),
              media_url: "/media-files/u/review.png",
            },
            expected_value: {
              official_names: ["Tamkeen HR Riyadh"],
              official_place_ids: ["ChIJ-official-1"],
            },
          },
        ],
        candidate_log: {
          locations: [],
          websites: [],
          media: [
            {
              kind: "media",
              verdict: "baseline",
              reason: "existing_media_baselined",
              source: "gallery",
              branch: "Tamkeen HR Riyadh",
              place_id: "ChIJ-official-1",
              count: 3,
            },
            {
              kind: "media",
              verdict: "alert",
              alert_type: "SUSPICIOUS_MEDIA",
              alert_status: "created",
              source: "review",
              branch: "Tamkeen HR Riyadh",
              place_id: "ChIJ-official-1",
              media_name: "accounts/1/locations/1/reviews/r1#0",
              content_sha256: "b".repeat(64),
              categories: ["spam_contact"],
              confidence: 0.82,
            },
            {
              kind: "media",
              verdict: "clean",
              source: "gallery",
              branch: "Tamkeen HR Riyadh",
              place_id: "ChIJ-official-1",
              media_name: "accounts/1/locations/1/media/g2",
              content_sha256: "c".repeat(64),
            },
          ],
          truncated: { locations: false, websites: false, media: true },
        },
      },
      isPending: false,
      isError: false,
      refetch: vi.fn(),
    });
    render(<GuardScanDetailPage />);

    expect(screen.getByText("Media checked")).toBeInTheDocument();
    expect(screen.getByText("Photos baselined (first sync)")).toBeInTheDocument();
    expect(screen.getByText("Photos flagged")).toBeInTheDocument();
    expect(screen.getByText("Media protection warning")).toBeInTheDocument();
    expect(screen.getAllByText("Suspicious photo").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Photo evidence").length).toBeGreaterThan(0);
    expect(
      screen.getAllByText("Contact details were found in the attached review text.").length,
    ).toBeGreaterThan(0);
    expect(screen.getByText("82%")).toBeInTheDocument();
    expect(screen.getAllByText("b".repeat(64)).length).toBeGreaterThan(0);
    expect(screen.getByAltText("Photo evidence")).toHaveAttribute(
      "src",
      "/media-files/u/review.png",
    );
    expect(
      screen.getByText(/ChIJ-official-1 · Review photo/),
    ).toBeInTheDocument();
    expect(screen.getByText("Gallery & review media")).toBeInTheDocument();
    expect(
      screen.getByText("accounts/1/locations/1/reviews/r1#0"),
    ).toBeInTheDocument();
    expect(screen.getAllByText("Spam / contact solicitation").length).toBeGreaterThan(0);
    expect(
      screen.getByText("Some rows were omitted at the per-scan cap."),
    ).toBeInTheDocument();
  });
});
