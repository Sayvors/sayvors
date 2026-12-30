"use client";

import Link from "next/link";
import { Suspense, type ReactNode } from "react";
import { useSearchParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";

import LogoLoader from "@/components/LogoLoader";
import SectionTabs from "@/components/dashboard/SectionTabs";
import SectionUpgradeCard from "@/components/dashboard/SectionUpgradeCard";
import PlanGate from "@/components/billing/PlanGate";
import CustomersTable from "@/components/dashboard/CustomersTable";
import LeadsBoard from "@/components/leads/LeadsBoard";
import ReviewFeedbackPanel from "@/components/dashboard/ReviewFeedbackPanel";
import CampaignsSection from "@/components/analytics/CampaignsSection";
import ReviewRequestLog from "@/components/dashboard/ReviewRequestLog";
import AskForReview from "@/components/dashboard/AskForReview";
import BulkReviewRequests from "@/components/dashboard/BulkReviewRequests";
import QRCodeGenerator from "@/components/dashboard/QRCodeGenerator";
import InboxView from "@/app/dashboard/inbox/InboxView";
import ReviewsPage from "@/app/dashboard/reviews/page";
import ApprovalsPage from "@/app/dashboard/approvals/page";
import TicketsPage from "@/app/dashboard/tickets/page";
import OutboxPage from "@/app/dashboard/outbox/page";
import { useI18n } from "@/lib/i18n/I18nProvider";
import { queryKeys } from "@/lib/query-keys";
import { getEntitlements } from "@/lib/api-billing";
import {
  featureAllowed,
  resolveTab,
  sectionByKey,
  sectionHref,
  visibleTabsFor,
} from "@/lib/dashboard-ia";
import { hasGrantedPilotFeature } from "@/lib/pilot-pricing";

const SECTION = sectionByKey("customers");

type InboxSourceKey = "all" | "reviews" | "feedback" | "approvals" | "tickets" | "outbox";
const INBOX_SOURCES: { key: string; labelKey: InboxSourceKey; view?: string }[] = [
  { key: "all", labelKey: "all" },
  { key: "reviews", labelKey: "reviews", view: "reviews" },
  { key: "feedback", labelKey: "feedback", view: "customer-feedback" },
  { key: "approvals", labelKey: "approvals", view: "approvals" },
  { key: "tickets", labelKey: "tickets", view: "tickets" },
  { key: "outbox", labelKey: "outbox", view: "outbox" },
];

function TabLink({
  href,
  active,
  children,
}: {
  href: string;
  active: boolean;
  children: ReactNode;
}) {
  return (
    <Link
      href={href}
      scroll={false}
      aria-current={active ? "page" : undefined}
      className={`inline-flex h-8 items-center rounded-full px-3 text-[11.5px] font-semibold transition ${
        active
          ? "bg-deep-violet text-white"
          : "bg-ink/[0.04] text-ink/70 hover:bg-ink/[0.08] hover:text-ink dark:bg-fog/[0.06] dark:text-fog/70 dark:hover:bg-fog/[0.1]"
      }`}
    >
      {children}
    </Link>
  );
}

function CustomersInner() {
  const { t } = useI18n();
  const searchParams = useSearchParams();
  const { data: entitlements } = useQuery({
    queryKey: queryKeys.billing.entitlements(),
    queryFn: getEntitlements,
  });
  const features = entitlements?.features;

  const tab = resolveTab(
    SECTION.tabs,
    searchParams.get("tab"),
    "inbox",
  );
  const visibleTabs = visibleTabsFor(SECTION, features);
  const view = searchParams.get("view") || "";
  const reviewsTab = searchParams.get("reviews_tab");
  const contactsView = searchParams.get("view") === "pipeline" ? "pipeline" : "contacts";

  const tabItems = visibleTabs.map((def) => ({
    key: def.key,
    label: t.ia.tabs[def.key],
    href: sectionHref(SECTION.href, def.key),
    pilot: hasGrantedPilotFeature(def.pilotKeys, features),
    active: tab === def.key,
  }));

  function renderInbox() {
    if (view === "reviews") {
      return (
        <div className="team-ui h-full min-h-0 overflow-hidden">
          <ReviewsPage />
        </div>
      );
    }
    if (view === "customer-feedback") {
      return (
        <div className="team-ui h-full min-h-0 overflow-y-auto p-4 sm:p-6">
          <ReviewFeedbackPanel showIntro={false} />
        </div>
      );
    }
    if (view === "approvals") {
      const raw = searchParams.get("approval_status") || searchParams.get("approval");
      const initial =
        raw === "approved" || raw === "rejected" || raw === "all"
          ? raw
          : "pending";
      return <ApprovalsPage initialStatus={initial} />;
    }
    if (view === "tickets") {
      const rawStatus =
        searchParams.get("ticket_status") || searchParams.get("status") || "open";
      const initialStatus =
        rawStatus === "all"
          ? ""
          : rawStatus === "resolved" || rawStatus === "dismissed" || rawStatus === "open"
            ? rawStatus
            : "open";
      const rawSeverity = searchParams.get("severity") || "";
      const initialSeverity = ["critical", "high", "medium", "low"].includes(rawSeverity)
        ? rawSeverity
        : "";
      const initialBranch =
        searchParams.get("branch") || searchParams.get("channel_id") || "";
      const focusTicket = searchParams.get("ticket") || "";
      return (
        <TicketsPage
          initialStatus={initialStatus}
          initialSeverity={initialSeverity}
          initialBranch={initialBranch}
          focusTicket={focusTicket}
        />
      );
    }
    if (view === "outbox") {
      const raw = searchParams.get("outbox_tab") || "pending";
      const initial =
        raw === "posted" || raw === "failed" || raw === "flagged"
          ? raw
          : "pending";
      return <OutboxPage initialTab={initial} />;
    }
    return <InboxView />;
  }

  function renderReviewRequests() {
    if (!featureAllowed(features, ["review_requests"])) {
      return (
        <div className="p-6">
          <SectionUpgradeCard sectionLabel={t.ia.tabs.reviewRequests} />
        </div>
      );
    }
    return (
      <div className="team-ui h-full min-h-0 overflow-y-auto p-4 sm:p-6">
        <div className="grid w-full gap-4">
          <CampaignsSection />
          <BulkReviewRequests channelId={null} />
          <div className="grid gap-4 lg:grid-cols-2">
            <AskForReview />
            <QRCodeGenerator />
          </div>
          <ReviewRequestLog />
        </div>
      </div>
    );
  }

  function renderCustomersLeads() {
    return (
      <div className="team-ui h-full min-h-0 overflow-hidden">
        <div className="flex h-full flex-col gap-3 p-4 sm:p-6">
          <div className="flex flex-wrap items-center gap-2">
            <TabLink
              href={sectionHref(SECTION.href, "customersLeads", { view: "contacts" })}
              active={contactsView === "contacts"}
            >
              {t.dashboard.customers.title}
            </TabLink>
            <TabLink
              href={sectionHref(SECTION.href, "customersLeads", { view: "pipeline" })}
              active={contactsView === "pipeline"}
            >
              {t.ia.inboxSources.leads}
            </TabLink>
          </div>
          {contactsView === "pipeline" ? (
            <div className="min-h-0 flex-1 overflow-y-auto">
              <PlanGate surface="/dashboard/leads">
                <LeadsBoard />
              </PlanGate>
            </div>
          ) : (
            <div className="min-h-0 flex-1">
              <CustomersTable />
            </div>
          )}
        </div>
      </div>
    );
  }

  return (
    <div className="team-ui flex h-full min-h-0 flex-col overflow-hidden bg-[var(--ui-page)]">
      <div className="shrink-0 px-4 pb-3 pt-3 sm:px-6 sm:pb-4 sm:pt-6">
        <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-1">
          <div className="min-w-0">
            <h1 className="text-[18px] font-bold tracking-tight text-[var(--ui-text)] sm:text-[22px]">
              {t.ia.sections.customers}
            </h1>
            <p className="mt-0.5 hidden max-w-2xl text-[12px] leading-relaxed text-[var(--ui-ink-2)] sm:block sm:text-[13px]">
              {t.ia.subtitles?.customers ?? ""}
            </p>
          </div>
          <div className="min-w-0 flex-1 sm:flex-none">
            <SectionTabs
              tabs={tabItems}
              ariaLabel={t.ia.sections.customers}
              className="mb-0"
            />
          </div>
        </div>
      </div>

      {tab === "inbox" && (
        <div className="mx-4 mt-2 flex shrink-0 flex-wrap items-center gap-1.5 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2.5 py-2 sm:mx-6">
          {INBOX_SOURCES.map((source) => {
            const active =
              source.view === undefined
                ? view === ""
                : view === source.view;
            return (
              <TabLink
                key={source.key}
                href={sectionHref(SECTION.href, "inbox", {
                  view: source.view,
                  channel: searchParams.get("channel") ?? undefined,
                })}
                active={active}
              >
                {t.ia.inboxSources?.[source.labelKey] ?? source.labelKey}
              </TabLink>
            );
          })}
          {reviewsTab && view === "reviews" && (
            <span className="ms-auto inline-flex items-center rounded-full bg-amber-100 px-2.5 py-1 text-[10.5px] font-semibold text-amber-800">
              {t.ia.approvalFilterHint ?? ""}
            </span>
          )}
        </div>
      )}

      <div className="min-h-0 flex-1 overflow-hidden">
        {tab === "inbox" && renderInbox()}
        {tab === "reviewRequests" && renderReviewRequests()}
        {tab === "customersLeads" && renderCustomersLeads()}
      </div>
    </div>
  );
}

export default function CustomersSection() {
  return (
    <Suspense
      fallback={
        <div className="flex h-full items-center justify-center">
          <LogoLoader size={32} />
        </div>
      }
    >
      <CustomersInner />
    </Suspense>
  );
}
