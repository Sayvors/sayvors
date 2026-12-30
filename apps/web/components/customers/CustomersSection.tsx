"use client";

import Link from "next/link";
import { Suspense, useEffect, type ReactNode } from "react";
import { useRouter, useSearchParams } from "next/navigation";

import LogoLoader from "@/components/LogoLoader";
import CustomersTable from "@/components/dashboard/CustomersTable";
import ReviewFeedbackPanel from "@/components/dashboard/ReviewFeedbackPanel";
import InboxView from "@/app/dashboard/inbox/InboxView";
import ReviewsPage from "@/app/dashboard/reviews/page";
import ApprovalsPage from "@/app/dashboard/approvals/page";
import TicketsPage from "@/app/dashboard/tickets/page";
import OutboxPage from "@/app/dashboard/outbox/page";
import { useI18n } from "@/lib/i18n/I18nProvider";
import { sectionByKey, sectionHref } from "@/lib/dashboard-ia";

const SECTION = sectionByKey("customers");

type InboxSourceKey =
  | "all"
  | "reviews"
  | "feedback"
  | "approvals"
  | "tickets"
  | "contacts";

/** One left-aligned header for the whole Customers inbox surface. */
const INBOX_SOURCES: { key: string; labelKey: InboxSourceKey; view?: string }[] = [
  { key: "all", labelKey: "all" },
  { key: "reviews", labelKey: "reviews", view: "reviews" },
  { key: "feedback", labelKey: "feedback", view: "customer-feedback" },
  { key: "approvals", labelKey: "approvals", view: "approvals" },
  { key: "tickets", labelKey: "tickets", view: "tickets" },
  { key: "contacts", labelKey: "contacts", view: "contacts" },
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
      className={`inline-flex h-8 shrink-0 items-center rounded-full px-3 text-[11.5px] font-semibold transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-deep-violet/40 ${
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
  const router = useRouter();

  // Review requests moved to Growth and the Leads pipeline folded into the
  // inbox's Leads filter: redirect legacy bookmarks instead of landing on an
  // unrelated view.
  const rawTab = searchParams.get("tab");
  const rawView = searchParams.get("view") || "";
  useEffect(() => {
    if (rawTab === "reviewRequests" || rawTab === "review-requests") {
      router.replace("/dashboard/growth?tab=reviewRequests");
    } else if (rawView === "pipeline") {
      router.replace("/dashboard/customers?tab=inbox&filter=leads");
    }
  }, [rawTab, rawView, router]);

  // Legacy `?tab=customersLeads` bookmarks land on the Customers (contacts)
  // view inside the single inbox header.
  const legacyContacts =
    rawTab === "customersLeads" ||
    rawTab === "customers-leads" ||
    rawTab === "contacts" ||
    rawTab === "leads";
  const view = legacyContacts ? "contacts" : rawView;
  const reviewsTab = searchParams.get("reviews_tab");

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

  function renderContacts() {
    return (
      <div className="team-ui h-full min-h-0 overflow-hidden">
        <div className="flex h-full flex-col gap-3 p-4 sm:p-6">
          <div className="min-h-0 flex-1">
            <CustomersTable />
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="team-ui flex h-full min-h-0 flex-col overflow-hidden bg-[var(--ui-page)]">
      <div className="shrink-0 px-4 pb-3 pt-3 sm:px-6 sm:pb-4 sm:pt-6">
        <h1 className="text-[18px] font-bold tracking-tight text-[var(--ui-text)] sm:text-[22px]">
          {t.ia.sections.customers}
        </h1>
        <p className="mt-0.5 hidden max-w-2xl text-[12px] leading-relaxed text-[var(--ui-ink-2)] sm:block sm:text-[13px]">
          {t.ia.subtitles?.customers ?? ""}
        </p>
        <nav
          aria-label={t.ia.sections.customers}
          className="mt-3 flex w-fit max-w-full flex-wrap items-center gap-1.5 rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-2.5 py-2"
        >
          {INBOX_SOURCES.map((source) => {
            const active =
              source.view === undefined ? view === "" : view === source.view;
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
        </nav>
      </div>

      <div className="min-h-0 flex-1 overflow-hidden">
        {view === "contacts" ? renderContacts() : renderInbox()}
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
