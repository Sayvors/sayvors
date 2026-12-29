import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import en from "@/lib/i18n/en";

const api = vi.hoisted(() => ({ apiFetch: vi.fn() }));
const queries = vi.hoisted(() => ({
  invalidateQueries: vi.fn(),
  useQuery: vi.fn(),
}));

vi.mock("@tanstack/react-query", () => ({
  useQuery: queries.useQuery,
  useQueryClient: () => ({ invalidateQueries: queries.invalidateQueries }),
}));

vi.mock("@/lib/api-rag", () => api);
vi.mock("@/lib/i18n/I18nProvider", () => ({
  useI18n: () => ({ locale: "en", dir: "ltr", t: en }),
}));

import GuardBrandProtection from "./GuardBrandProtection";

const OVERVIEW = {
  brand: {
    id: "brand-1",
    name: "Tamkeen HR",
    region_code: "SA",
    center_lat: null as number | null,
    center_lng: null as number | null,
    radius_meters: 15000,
    official_domains: ["tamkeen.example"],
    approved_domains: [] as string[],
    website_scan_enabled: true,
    website_scan_available: true,
    alert_email: "owner@example.com",
    scan_enabled: true,
    scan_interval_hours: 12,
    last_scan_at: "2026-12-22T10:00:00Z" as string | null,
    next_scan_at: "2026-12-22T22:00:00Z" as string | null,
    last_scan_error: null as string | null,
    consecutive_failures: 0,
    places_configured: true,
    free_fallback_enabled: true,
  },
  keywords: [
    {
      id: "kw-1",
      keyword: "تمكين",
      language: "ar",
      enabled: true,
      created_at: "2026-12-20T10:00:00Z",
    },
  ],
  whitelist: [
    {
      id: "wl-1",
      place_id: "ChIJ-official-1",
      channel_id: "ch-1",
      official_name: "Tamkeen HR Riyadh",
      official_phone: "+966500000001",
      official_website: "https://tamkeen.example",
      address: "King Fahd Rd, Riyadh",
      source: "google_channel",
      is_active: true,
      validation_status: "unchecked" as string,
      last_validated_at: null as string | null,
      removable: false,
    },
    {
      id: "wl-2",
      place_id: "ChIJ-manual-1",
      channel_id: null,
      official_name: "Tamkeen HR Jeddah",
      official_phone: "+966500000002",
      official_website: null,
      address: null,
      source: "manual",
      is_active: true,
      validation_status: "unchecked" as string,
      last_validated_at: null as string | null,
      removable: true,
    },
  ],
  scans: [
    {
      id: "scan-1",
      source: "manual",
      status: "ok",
      queries: 1,
      candidates: 3,
      alerts_created: 1,
      alerts: [
        {
          id: "alert-1",
          type: "FAKE_LISTING",
          place_id: "ChIJ-fake-1",
          name: "Tamkeen HR Riyadh clone",
        },
      ],
      error: null,
      created_at: "2026-12-22T10:00:00Z",
    },
    {
      id: "scan-2",
      source: "scheduled",
      status: "failed",
      queries: 0,
      candidates: 0,
      alerts_created: 0,
      alerts: [],
      error: "Places search is temporarily unavailable.",
      created_at: "2026-12-21T22:00:00Z",
    },
  ],
  alerts_summary: { total: 1, open: 1, open_fake: 1, open_tampered: 0 },
};

const ALERTS = {
  items: [
    {
      id: "alert-1",
      alert_type: "FAKE_LISTING",
      status: "OPEN",
      place_id: "ChIJ-fake-1",
      channel_id: null,
      guard_change_id: null,
      listing_name: "Tamkeen HR Riyadh clone",
      address: "Olaya, Riyadh",
      google_maps_uri:
        "https://maps.google.com/?cid=ChIJ-fake-1" as string | null,
      report_url:
        "https://support.google.com/business/contact/business_redressal_form",
      detected_value: { phone: "+966555555555", website: "https://scam.example" },
      expected_value: {
        official_phones: ["+966500000001"],
        official_websites: ["tamkeen.example"],
      },
      severity: "high",
      confidence: 0.95,
      source_keyword: "Tamkeen HR",
      first_seen_at: "2026-12-22T10:00:00Z",
      last_seen_at: "2026-12-22T10:00:00Z",
      reported_at: null,
      resolved_at: null,
      notes: null,
    },
  ],
  total: 1,
  limit: 100,
  offset: 0,
};

let overview = OVERVIEW;
let alertsPayload: {
  items: Array<Record<string, unknown>>;
  total: number;
  limit: number;
  offset: number;
} = ALERTS;

function mockQueries() {
  queries.useQuery.mockImplementation(
    (options: { queryKey: readonly unknown[] }) => {
      const key = options.queryKey;
      if (key[0] === "guard" && key[1] === "brand") {
        return {
          data: overview,
          isPending: false,
          isError: false,
          refetch: vi.fn(),
        };
      }
      if (key[0] === "guard" && key[1] === "brand-alerts") {
        return {
          data: alertsPayload,
          isPending: false,
          isError: false,
          refetch: vi.fn(),
        };
      }
      throw new Error(`unexpected query ${JSON.stringify(key)}`);
    },
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  overview = OVERVIEW;
  alertsPayload = ALERTS;
  mockQueries();
  api.apiFetch.mockResolvedValue({
    configured: true,
    queries: 1,
    candidates: 2,
    alerts_created: 1,
  });
});

afterEach(() => {
  cleanup();
});

describe("GuardBrandProtection", () => {
  it("shows instructions, official branches, configuration, scans and alerts separately", () => {
    render(<GuardBrandProtection />);

    expect(screen.getByText("How brand protection works")).toBeInTheDocument();
    // Brand configuration summary sits above the official branches card.
    const configButton = screen.getByRole("button", { name: "Brand configuration" });
    const branchesTitle = screen.getByText("Official branches under your brand");
    expect(
      configButton.compareDocumentPosition(branchesTitle) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(screen.getByText("Tamkeen HR")).toBeInTheDocument();
    expect(screen.getByText("tamkeen.example")).toBeInTheDocument();
    expect(screen.getByText("Official branches under your brand")).toBeInTheDocument();
    expect(screen.getByText("Tamkeen HR Riyadh")).toBeInTheDocument();
    expect(screen.getByText("Tamkeen HR Jeddah")).toBeInTheDocument();
    // Brand details and add-branch forms live in dialogs, not inline.
    expect(screen.queryByText("Brand details")).not.toBeInTheDocument();
    expect(screen.queryByText("Extra search names")).not.toBeInTheDocument();
    expect(screen.queryByText("Add a new official branch")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Add official branch/ })).toBeInTheDocument();
    expect(screen.getByText("Scans & results")).toBeInTheDocument();
    expect(screen.getByText("Suspicious listings, websites & edits")).toBeInTheDocument();

    // Scan results include both completed and failed rows with details.
    expect(screen.getByText("Tamkeen HR Riyadh clone")).toBeInTheDocument();
    expect(
      screen.getByText(/Places search is temporarily unavailable/),
    ).toBeInTheDocument();
    expect(screen.getByText("1 new alert(s)")).toBeInTheDocument();

    // Alert exposes manual Google Maps + report actions and no auto-report claim.
    const report = screen.getByRole("link", { name: "Open Google report form" });
    expect(report).toHaveAttribute(
      "href",
      "https://support.google.com/business/contact/business_redressal_form",
    );
    expect(
      screen.getByRole("link", { name: "Open on Google Maps" }),
    ).toHaveAttribute(
      "href",
      "https://www.google.com/maps/place/?q=place_id:ChIJ-fake-1",
    );
    expect(screen.getByText("Alert actions")).toBeInTheDocument();
    expect(
      screen.getByText(/Open on Google Maps shows the exact listing/),
    ).toBeInTheDocument();

    // Explanatory info is shown after the working content, not above it.
    const info = screen.getByText("How brand protection works");
    const alerts = screen.getByText("Suspicious listings, websites & edits");
    expect(
      info.compareDocumentPosition(alerts) & Node.DOCUMENT_POSITION_PRECEDING,
    ).toBeTruthy();
  });

  it("keeps scanning available through the free Maps fallback when Places is not configured", () => {
    overview = {
      ...OVERVIEW,
      brand: {
        ...OVERVIEW.brand,
        places_configured: false,
        free_fallback_enabled: true,
        last_scan_at: null,
        next_scan_at: null,
      },
      scans: [],
    };
    mockQueries();
    render(<GuardBrandProtection />);

    expect(
      screen.getByText(/Listing scans will use the free Google Maps estimate fallback/),
    ).toBeInTheDocument();
    expect(screen.getByText("Last scan")).toBeInTheDocument();
    expect(screen.getByText("Not scanned yet")).toBeInTheDocument();
    expect(
      screen.getByText(/Using the free Google Maps estimate fallback/),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Scan now" })).toBeEnabled();
    expect(
      screen.getByText("No scans yet. Run Scan now to check Google and the web."),
    ).toBeInTheDocument();
  });

  it("keeps scanning available through website protection when Places and fallback are off", () => {
    overview = {
      ...OVERVIEW,
      brand: {
        ...OVERVIEW.brand,
        places_configured: false,
        free_fallback_enabled: false,
        website_scan_enabled: true,
        website_scan_available: true,
        last_scan_at: null,
        next_scan_at: null,
      },
      scans: [],
    };
    mockQueries();
    render(<GuardBrandProtection />);

    expect(
      screen.getByText(/Google listing checks are skipped; website protection/),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Scan now" })).toBeEnabled();
  });

  it("disables scanning only when Places, fallback and website protection are off", () => {
    overview = {
      ...OVERVIEW,
      brand: {
        ...OVERVIEW.brand,
        places_configured: false,
        free_fallback_enabled: false,
        website_scan_enabled: false,
        website_scan_available: true,
        last_scan_at: null,
        next_scan_at: null,
      },
      scans: [],
    };
    mockQueries();
    render(<GuardBrandProtection />);

    expect(
      screen.getByText(/Google Places API and the free Maps fallback are disabled/),
    ).toBeInTheDocument();
    expect(screen.queryByText("Next scan")).not.toBeInTheDocument();
    expect(screen.queryByText("Last scan")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Scan now" })).toBeDisabled();
    expect(
      screen.getByText("Scanning is unavailable until Google or website protection is configured."),
    ).toBeInTheDocument();
  });

  it("selects multiple alerts and applies bulk actions", async () => {
    const second = {
      ...ALERTS.items[0],
      id: "alert-2",
      listing_name: "Tamkeen HR Jeddah clone",
      place_id: "ChIJ-fake-2",
      google_maps_uri: "https://maps.google.com/?cid=ChIJ-fake-2",
    };
    alertsPayload = {
      ...ALERTS,
      items: [ALERTS.items[0], second],
      total: 2,
    };
    mockQueries();
    api.apiFetch.mockImplementation(async (url: string, init?: RequestInit) => {
      if (url === "/api/v1/guard/alerts/bulk-status" && init?.method === "POST") {
        return { updated: 2, skipped: 0 };
      }
      if (url === "/api/v1/guard/alerts/bulk-whitelist" && init?.method === "POST") {
        return { updated: 2, skipped: 0 };
      }
      return {};
    });

    render(<GuardBrandProtection />);
    fireEvent.click(screen.getByRole("checkbox", { name: "Select all" }));

    const toolbar = screen.getByRole("toolbar");
    expect(toolbar).toHaveTextContent("2 selected");
    fireEvent.click(within(toolbar).getByRole("button", { name: "Mark resolved" }));

    await waitFor(() =>
      expect(api.apiFetch).toHaveBeenCalledWith(
        "/api/v1/guard/alerts/bulk-status",
        expect.objectContaining({
          method: "POST",
          body: JSON.stringify({
            alert_ids: ["alert-1", "alert-2"],
            status: "RESOLVED",
          }),
        }),
      ),
    );
    expect(
      await screen.findByText("2 alert(s) marked resolved."),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("checkbox", { name: "Select all" }));
    const toolbar2 = screen.getByRole("toolbar");
    fireEvent.click(
      within(toolbar2).getByRole("button", { name: "This is my official branch" }),
    );
    await waitFor(() =>
      expect(api.apiFetch).toHaveBeenCalledWith(
        "/api/v1/guard/alerts/bulk-whitelist",
        expect.objectContaining({
          method: "POST",
          body: JSON.stringify({ alert_ids: ["alert-1", "alert-2"] }),
        }),
      ),
    );
    expect(
      await screen.findByText("2 listing(s) whitelisted as official branches."),
    ).toBeInTheDocument();
  });

  it("runs a manual scan and reports its result", async () => {
    render(<GuardBrandProtection />);

    fireEvent.click(screen.getByRole("button", { name: "Scan now" }));

    await waitFor(() =>
      expect(api.apiFetch).toHaveBeenCalledWith(
        "/api/v1/guard/brand/scan-now",
        expect.objectContaining({ method: "POST" }),
      ),
    );
    expect(
      await screen.findByText(
        "Scan finished: 1 query(s), 2 candidate(s) checked, 1 new alert(s).",
      ),
    ).toBeInTheDocument();
  });

  it("validates official branches and shows the result", async () => {
    overview = {
      ...OVERVIEW,
      whitelist: [
        { ...OVERVIEW.whitelist[0], validation_status: "not_found" },
        OVERVIEW.whitelist[1],
      ],
    };
    mockQueries();
    api.apiFetch.mockResolvedValueOnce({
      checked: 2,
      counts: { valid: 1, not_found: 1, moved: 0 },
      items: [],
    });
    render(<GuardBrandProtection />);

    expect(screen.getByText("Not found on Google")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Validate branches" }));

    await waitFor(() =>
      expect(api.apiFetch).toHaveBeenCalledWith(
        "/api/v1/guard/brand/whitelist/validate",
        { method: "POST" },
      ),
    );
    expect(
      await screen.findByText(
        "2 branch(es) checked: 1 valid, 1 not found, 0 moved.",
      ),
    ).toBeInTheDocument();
  });

  it("records a manual submission on an alert", async () => {
    render(<GuardBrandProtection />);

    fireEvent.click(screen.getByRole("button", { name: "Record submission" }));
    fireEvent.change(screen.getByLabelText(/Case \/ ticket id/), {
      target: { value: "CASE-9" },
    });
    fireEvent.change(screen.getByLabelText(/Submitted to/), {
      target: { value: "google_redressal" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save submission" }));

    await waitFor(() =>
      expect(api.apiFetch).toHaveBeenCalledWith(
        "/api/v1/guard/alerts/alert-1/case",
        expect.objectContaining({
          method: "POST",
          body: JSON.stringify({
            case_id: "CASE-9",
            submission_channel: "google_redressal",
            outcome: null,
            submitted: true,
          }),
        }),
      ),
    );
    expect(
      await screen.findByText("Submission details saved."),
    ).toBeInTheDocument();
  });

  it("records a manual submission on an alert", async () => {
    render(<GuardBrandProtection />);

    fireEvent.click(screen.getByRole("button", { name: "Record submission" }));
    fireEvent.change(screen.getByLabelText(/Case \/ ticket id/), {
      target: { value: "CASE-9" },
    });
    fireEvent.change(screen.getByLabelText(/Submitted to/), {
      target: { value: "google_redressal" },
    });
    fireEvent.change(screen.getByLabelText(/Outcome/), {
      target: { value: "pending" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save submission" }));

    await waitFor(() =>
      expect(api.apiFetch).toHaveBeenCalledWith(
        "/api/v1/guard/alerts/alert-1/case",
        expect.objectContaining({
          method: "POST",
          body: JSON.stringify({
            case_id: "CASE-9",
            submission_channel: "google_redressal",
            outcome: "pending",
            submitted: true,
          }),
        }),
      ),
    );
    expect(
      await screen.findByText("Submission details saved."),
    ).toBeInTheDocument();

    // Empty/invalid submissions are not sent.
    const before = api.apiFetch.mock.calls.length;
    fireEvent.click(screen.getByRole("button", { name: "Record submission" }));
    fireEvent.change(screen.getByLabelText(/Case \/ ticket id/), {
      target: { value: "   " },
    });
    fireEvent.change(screen.getByLabelText(/Submitted to/), {
      target: { value: "" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save submission" }));
    await waitFor(() => {
      expect(api.apiFetch.mock.calls.length).toBe(before);
    });
  });

  it("renders website impersonation alerts with evidence and safe actions", async () => {
    const websiteAlert = {
      ...ALERTS.items[0],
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
          "suspicious_keyword",
          "login_form",
          "official_claim",
          "newly_registered_domain",
          "web_risk_flagged",
          "homoglyph_domain",
        ],
        fetch_status: "ok",
        registrar: "Example Registrar, Inc.",
        abuse_email: "abuse@example-registrar.example",
        domain_created_at: "2026-12-01T00:00:00Z",
        domain_age_days: 23,
        web_risk_flagged: true,
        final_url: "https://tamkeen-login.xyz/account",
        http_status: 200,
      },
      expected_value: {
        official_domains: ["tamkeen.example"],
        approved_domains: ["partner.example"],
      },
      severity: "high",
      confidence: 0.94,
      source_keyword: '"Tamkeen HR" login',
    };
    alertsPayload = { ...ALERTS, items: [websiteAlert], total: 1 };
    mockQueries();
    render(<GuardBrandProtection />);

    expect(
      screen.getByText("Page contains a login form or password field"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Domain uses lookalike/homoglyph characters"),
    ).toBeInTheDocument();
    expect(screen.getByText("Example Registrar, Inc.")).toBeInTheDocument();
    expect(screen.getByText("abuse@example-registrar.example")).toBeInTheDocument();
    expect(screen.getByText(/23 days/)).toBeInTheDocument();
    expect(screen.getByText("Google Web Risk")).toBeInTheDocument();
    expect(screen.getByText("Flagged")).toBeInTheDocument();
    expect(screen.getByText("HTTP status")).toBeInTheDocument();
    const openWebsite = screen.getByRole("link", { name: "Open website" });
    expect(openWebsite).toHaveAttribute(
      "href",
      "https://tamkeen-login.xyz/account",
    );
    const safeBrowsing = screen.getByRole("link", {
      name: "Report to Google Safe Browsing",
    });
    expect(safeBrowsing).toHaveAttribute(
      "href",
      "https://safebrowsing.google.com/safebrowsing/report_phish/",
    );
    const registrar = screen.getByRole("link", { name: "Registrar lookup" });
    expect(registrar).toHaveAttribute(
      "href",
      "https://lookup.icann.org/en/lookup?q=tamkeen-login.xyz",
    );
    expect(screen.queryByRole("link", { name: "Open on Google Maps" })).not.toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Report guide" }),
    ).toHaveAttribute(
      "href",
      "/dashboard/guard/alerts/web-alert-1/report-guide",
    );
    expect(
      screen.getByRole("button", { name: "This is my official/partner website" }),
    ).toBeInTheDocument();

    fireEvent.click(
      screen.getByRole("button", { name: "This is my official/partner website" }),
    );
    await waitFor(() =>
      expect(api.apiFetch).toHaveBeenCalledWith(
        "/api/v1/guard/alerts/web-alert-1/whitelist",
        expect.objectContaining({ method: "POST" }),
      ),
    );
  });

  it("filters website alerts and bulk-whitelists website domains", async () => {
    const websiteAlert = {
      ...ALERTS.items[0],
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
        signals: ["brand_in_domain"],
      },
      expected_value: { official_domains: ["tamkeen.example"] },
    };
    alertsPayload = { ...ALERTS, items: [websiteAlert], total: 1 };
    mockQueries();
    api.apiFetch.mockResolvedValue({ updated: 1, skipped: 0 });
    render(<GuardBrandProtection />);

    const filter = screen.getByRole("button", { name: "Impersonation website" });
    expect(filter).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(filter);
    expect(filter).toHaveAttribute("aria-pressed", "true");
    expect(
      screen.getByRole("button", { name: "Lookalike domain" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Unauthorized agent site" }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Unexpected subdomain" }),
    ).toBeInTheDocument();

    fireEvent.click(
      screen.getByRole("checkbox", { name: "Select Tamkeen HR - Secure Login" }),
    );
    const toolbar = screen.getByRole("toolbar");
    fireEvent.click(
      within(toolbar).getByRole("button", {
        name: "This is my official/partner website",
      }),
    );

    await waitFor(() =>
      expect(api.apiFetch).toHaveBeenCalledWith(
        "/api/v1/guard/alerts/bulk-whitelist",
        expect.objectContaining({
          method: "POST",
          body: JSON.stringify({ alert_ids: ["web-alert-1"] }),
        }),
      ),
    );
    expect(
      await screen.findByText("1 website(s) added to approved domains."),
    ).toBeInTheDocument();
  });

  it("renders readable unauthorized-edit changes with origin and pending flags", () => {
    const longOld = `Old description ${"a".repeat(180)}`;
    const longNew = `Unauthorized description ${"b".repeat(180)}`;
    const tamperAlert = {
      ...ALERTS.items[0],
      id: "tamper-1",
      alert_type: "DATA_TAMPERED",
      place_id: "ChIJ-official-1",
      listing_name: "Tamkeen HR Riyadh",
      address: "King Fahd Rd, Riyadh",
      source: "mcp",
      source_keyword: "تمكين",
      detected_value: {
        origin: "merchant_edit",
        changes: [
          {
            field: "title",
            label: "Business name",
            old: "Tamkeen HR",
            new: "Tamkeen HR Riyadh",
          },
          {
            field: "description",
            label: "Description",
            old: longOld,
            new: longNew,
          },
          {
            field: "regular_hours",
            label: "Regular hours",
            old: '{"Monday":{"open":"09:00","close":"17:00","closed":false,"all_day":false}}',
            new: '{"Monday":{"open":"00:00","close":"24:00","closed":false,"all_day":true}}',
          },
          {
            field: "attributes",
            label: "Attributes",
            old: '{"url_instagram":"https://instagram.com/old"}',
            new: '{"url_instagram":"https://instagram.com/new"}',
          },
          {
            field: "phone_primary",
            label: "Phone (unchanged)",
            old: "+966500000001",
            new: "+966500000001",
          },
          {
            field: "website",
            label: "Website (empty row)",
            old: "",
            new: "",
          },
          {
            field: "phone_primary",
            label: "Phone (pending)",
            old: "+966500000001",
            new: "+966500000001",
            origin: "pending_edit",
          },
          {
            field: "website",
            label: "Website (Maps)",
            old: "",
            new: "",
            origin: "diff_mask",
          },
        ],
      },
      expected_value: { official_phone: "+966500000001" },
    };
    alertsPayload = { ...ALERTS, items: [tamperAlert], total: 1 };
    mockQueries();
    const { container } = render(<GuardBrandProtection />);

    expect(screen.getByText("MCP check")).toBeInTheDocument();
    expect(
      screen.getByText(
        "Where it came from: Merchant profile changed between checks",
      ),
    ).toBeInTheDocument();
    expect(screen.getByText("4 fields changed")).toBeInTheDocument();
    expect(screen.getByText("2 Google edit flag(s)")).toBeInTheDocument();
    expect(screen.getByText("Mon: 09:00–17:00")).toBeInTheDocument();
    expect(screen.getByText("Mon: Open 24 hours")).toBeInTheDocument();
    expect(
      screen.getByText("Instagram: https://instagram.com/old"),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Instagram: https://instagram.com/new"),
    ).toBeInTheDocument();
    expect(container.textContent).not.toContain("[object Object]");
    expect(container.textContent).not.toContain('{"Monday"');
    expect(screen.queryByText("Phone (unchanged)")).not.toBeInTheDocument();
    expect(
      screen.queryByText("Website (empty row)"),
    ).not.toBeInTheDocument();
    expect(screen.getByText("Phone (pending)")).toBeInTheDocument();
    expect(screen.getByText("Website (Maps)")).toBeInTheDocument();
    expect(screen.getByText("Pending edit")).toBeInTheDocument();
    expect(screen.getByText("Maps difference")).toBeInTheDocument();
    expect(
      screen.getByText("Google has not published the new value yet."),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Google does not say who made the edit/),
    ).toBeInTheDocument();
    expect(screen.getByText("ChIJ-official-1 · تمكين")).toBeInTheDocument();

    const longOldNode = screen.getByText(longOld);
    expect(longOldNode).toHaveClass("line-clamp-3");
    fireEvent.click(screen.getByRole("button", { name: "Show full value" }));
    expect(longOldNode).not.toHaveClass("line-clamp-3");
    expect(
      screen.getByRole("button", { name: "Show less" }),
    ).toBeInTheDocument();
  });

  it("shows suspicious media evidence and ignores the photo", async () => {
    const mediaAlert = {
      ...ALERTS.items[0],
      id: "media-alert-1",
      alert_type: "SUSPICIOUS_MEDIA",
      place_id: "media:row-1",
      channel_id: "ch-1",
      listing_name: "Tamkeen HR Riyadh",
      google_maps_uri:
        "https://www.google.com/maps/place/?q=place_id:ChIJ-official-1",
      detected_value: {
        media_source: "gallery",
        media_kind: "image",
        branch_place_id: "ChIJ-official-1",
        branch_name: "Tamkeen HR Riyadh",
        categories: ["spam_contact", "scam_fraud"],
        category_labels: ["Spam / contact solicitation", "Scam or fraud"],
        confidence: 0.92,
        summary: "The photo promotes a fake loan offer.",
        reasons: ["Loan offer and contact number"],
        content_sha256: "a".repeat(64),
        media_url: "/media-files/u/abcdef.png",
        google_media_name: "accounts/1/locations/1/media/g1",
      },
      expected_value: {
        official_names: ["Tamkeen HR Riyadh"],
        official_place_ids: ["ChIJ-official-1"],
      },
    };
    alertsPayload = { ...ALERTS, items: [mediaAlert], total: 1 };
    mockQueries();
    api.apiFetch.mockResolvedValue({ ...mediaAlert, status: "IGNORED" });
    render(<GuardBrandProtection />);

    expect(screen.getAllByText("Suspicious photo").length).toBeGreaterThan(0);
    expect(screen.getByText("Photo evidence")).toBeInTheDocument();
    expect(screen.getByText("Spam / contact details")).toBeInTheDocument();
    expect(
      screen.getByText("The photo promotes a fake loan offer."),
    ).toBeInTheDocument();
    expect(screen.getByText("92%")).toBeInTheDocument();
    expect(screen.getByText("a".repeat(64))).toBeInTheDocument();
    expect(screen.getByAltText("Photo evidence")).toHaveAttribute(
      "src",
      "/media-files/u/abcdef.png",
    );
    expect(
      screen.getByText(/Branch: ChIJ-official-1 · Google gallery\/profile photo/),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Open on Google Maps" }),
    ).toHaveAttribute(
      "href",
      "https://www.google.com/maps/place/?q=place_id:ChIJ-official-1",
    );
    expect(
      screen.queryByRole("button", { name: "This is my official branch" }),
    ).not.toBeInTheDocument();

    fireEvent.click(
      screen.getByRole("button", { name: "Delete from Google gallery" }),
    );
    expect(
      screen.getByText(/Delete this photo from your Google Business Profile gallery/),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Delete photo" }));
    await waitFor(() =>
      expect(api.apiFetch).toHaveBeenCalledWith(
        "/api/v1/guard/alerts/media-alert-1/media/delete",
        expect.objectContaining({ method: "POST" }),
      ),
    );
    expect(
      await screen.findByText(
        "Photo deleted from your Google gallery and the alert is resolved.",
      ),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Ignore photo" }));
    await waitFor(() =>
      expect(api.apiFetch).toHaveBeenCalledWith(
        "/api/v1/guard/alerts/media-alert-1/status",
        expect.objectContaining({
          method: "POST",
          body: JSON.stringify({ status: "IGNORED" }),
        }),
      ),
    );
  });

  it("summarizes raw scan failures instead of dumping SQL", () => {
    const rawSql = `(asyncpg.exceptions.InterfaceError) connection is closed
[SQL: SELECT guard_brand_scan.id FROM guard_brand_scan]
[parameters: ()]`;
    overview = {
      ...OVERVIEW,
      brand: { ...OVERVIEW.brand, last_scan_error: rawSql },
      scans: [
        { ...OVERVIEW.scans[0], status: "failed", error: rawSql, alerts: [] },
        OVERVIEW.scans[1],
      ],
    };
    mockQueries();
    render(<GuardBrandProtection />);

    const messages = screen.getAllByText(
      /Database connection dropped during the scan/,
    );
    expect(messages.length).toBeGreaterThanOrEqual(2);
    expect(document.body.textContent).not.toContain("[SQL:");
    expect(document.body.textContent).not.toContain("InterfaceError");
    expect(messages[0]).toHaveAttribute("title", rawSql);
  });

  it("opens brand configuration in a dialog, saves and closes", async () => {
    api.apiFetch.mockResolvedValueOnce({ ...overview });
    render(<GuardBrandProtection />);

    fireEvent.click(screen.getByRole("button", { name: "Brand configuration" }));
    const dialog = screen.getByRole("dialog", { name: "Brand configuration" });
    expect(within(dialog).getByText("Brand details")).toBeInTheDocument();
    expect(within(dialog).getByText("Extra search names")).toBeInTheDocument();
    expect(within(dialog).getByText("Always searched")).toBeInTheDocument();

    fireEvent.change(within(dialog).getByDisplayValue("Tamkeen HR"), {
      target: { value: "Tamkeen HR Plus" },
    });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save settings" }));

    await waitFor(() =>
      expect(api.apiFetch).toHaveBeenCalledWith(
        "/api/v1/guard/brand",
        expect.objectContaining({
          method: "PUT",
          body: expect.stringContaining('"name":"Tamkeen HR Plus"'),
        }),
      ),
    );
    await waitFor(() =>
      expect(
        screen.queryByRole("dialog", { name: "Brand configuration" }),
      ).not.toBeInTheDocument(),
    );
    expect(await screen.findByText("Brand settings saved.")).toBeInTheDocument();

    // Escape closes the dialog too.
    fireEvent.click(screen.getByRole("button", { name: "Brand configuration" }));
    expect(
      screen.getByRole("dialog", { name: "Brand configuration" }),
    ).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(
      screen.queryByRole("dialog", { name: "Brand configuration" }),
    ).not.toBeInTheDocument();
  });

  it("opens the add official branch dialog and submits the new branch", async () => {
    api.apiFetch.mockResolvedValueOnce({});
    render(<GuardBrandProtection />);

    fireEvent.click(screen.getByRole("button", { name: "+ Add official branch" }));
    const dialog = screen.getByRole("dialog", {
      name: "Add a new official branch",
    });
    fireEvent.change(within(dialog).getByLabelText(/Google Place ID/), {
      target: { value: " ChIJ-new-branch " },
    });
    fireEvent.change(within(dialog).getByLabelText(/Official name/), {
      target: { value: "Tamkeen HR Dammam" },
    });
    fireEvent.change(within(dialog).getByLabelText(/Official phone/), {
      target: { value: "+966500000003" },
    });
    fireEvent.change(within(dialog).getByLabelText(/Official website/), {
      target: { value: "https://tamkeen.example" },
    });
    fireEvent.click(
      within(dialog).getByRole("button", { name: "Add official branch" }),
    );

    await waitFor(() =>
      expect(api.apiFetch).toHaveBeenCalledWith(
        "/api/v1/guard/brand/whitelist",
        expect.objectContaining({
          method: "POST",
          body: JSON.stringify({
            place_id: "ChIJ-new-branch",
            official_name: "Tamkeen HR Dammam",
            official_phone: "+966500000003",
            official_website: "https://tamkeen.example",
          }),
        }),
      ),
    );
    await waitFor(() =>
      expect(
        screen.queryByRole("dialog", { name: "Add a new official branch" }),
      ).not.toBeInTheDocument(),
    );
    expect(await screen.findByText("Official branch added.")).toBeInTheDocument();
  });

  it("paginates scans and lets the owner choose rows per page", () => {
    overview = {
      ...OVERVIEW,
      scans: Array.from({ length: 12 }, (_, i) => ({
        ...OVERVIEW.scans[0],
        id: `scan-${i + 1}`,
        status: "ok",
        alerts: [],
        alerts_created: 0,
        created_at: `2026-12-${String(29 - i).padStart(2, "0")}T10:00:00Z`,
      })),
    };
    mockQueries();
    render(<GuardBrandProtection />);

    expect(screen.getByText("Showing 1–10 of 12")).toBeInTheDocument();
    expect(screen.getByText("Page 1 of 2")).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: /View details/ })).toHaveLength(10);

    const pageSize = screen.getByLabelText("Rows per page");
    expect(
      Array.from((pageSize as HTMLSelectElement).options).map((o) => o.value),
    ).toEqual(["10", "20", "30", "40", "50"]);

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByText("Showing 11–12 of 12")).toBeInTheDocument();
    expect(screen.getByText("Page 2 of 2")).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: /View details/ })).toHaveLength(2);

    fireEvent.click(screen.getByRole("button", { name: "Previous" }));
    fireEvent.change(pageSize, { target: { value: "20" } });
    expect(screen.getByText("Showing 1–12 of 12")).toBeInTheDocument();
    expect(screen.getByText("Page 1 of 1")).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: /View details/ })).toHaveLength(12);
    expect(pageSize).toHaveValue("20");
  });

  it("can hide alerts and docs when Protection renders them in other tabs", () => {
    render(<GuardBrandProtection showAlerts={false} showGuide={false} />);
    expect(
      screen.queryByText("Suspicious listings, websites & edits"),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByText("How brand protection works"),
    ).not.toBeInTheDocument();
    expect(
      screen.getByText("Official branches under your brand"),
    ).toBeInTheDocument();
    expect(screen.getByText("Scans & results")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Brand configuration" }),
    ).toBeInTheDocument();
  });
});
