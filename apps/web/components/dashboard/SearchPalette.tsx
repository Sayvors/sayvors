"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { useI18n } from "@/lib/i18n/I18nProvider";
import type { Dict } from "@/lib/i18n/en";
import { apiFetch } from "@/lib/api-rag";
import {
  DASHBOARD_SECTIONS,
  SETTINGS_TABS,
  sectionHref,
} from "@/lib/dashboard-ia";

type SearchSection = "sections" | "tabs" | "settings" | "actions" | "branches" | "customers" | "tickets";

function keywordsFor(t: Dict, ...keys: string[]): string {
  const map = t.ia.search.keywords as Record<string, string>;
  return keys
    .map((key) => map[key] || "")
    .filter(Boolean)
    .join(" ");
}

/** Tab destinations whose localized feature name must also match search. */
const TAB_FEATURE_LABELS: Record<string, keyof Dict["ia"]["features"]> = {
  reviewRequests: "campaigns",
  alertsCases: "guardAlerts",
  branchChanges: "branchChanges",
  scanningMonitoring: "brandProtection",
  performance: "performance",
  visibility: "visibility",
  content: "content",
  monthlyReport: "monthlyReports",
  historyScheduling: "historyScheduling",
  accountTeam: "profileTeam",
};

interface SearchEntry {
  label: string;
  hint: string;
  keywords: string;
  href: string;
  section: SearchSection;
}

interface DynamicEntry {
  label: string;
  sub: string;
  href: string;
  section: "branches" | "customers" | "tickets";
}

export default function SearchPalette({ onClose }: { onClose: () => void }) {
  const router = useRouter();
  const { t } = useI18n();
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const [dynamic, setDynamic] = useState<DynamicEntry[]>([]);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      const [locations, customers, tickets] = await Promise.allSettled([
        apiFetch("/api/v1/locations"),
        apiFetch("/api/v1/customers?limit=100"),
        apiFetch("/api/v1/tickets?limit=100"),
      ]);
      if (cancelled) return;
      const out: DynamicEntry[] = [];
      if (locations.status === "fulfilled" && Array.isArray(locations.value)) {
        for (const row of locations.value as { id?: string; name?: string; address?: string }[]) {
          if (!row.id) continue;
          out.push({
            label: row.name || row.id,
            sub: row.address || "",
            href: `/dashboard/branches?tab=allBranches&branch=${encodeURIComponent(row.id)}`,
            section: "branches",
          });
        }
      }
      if (customers.status === "fulfilled") {
        const list = (customers.value?.customers ?? []) as { contact_phone?: string; display_name?: string; username?: string; channel_id?: string; key?: string }[];
        for (const row of list.slice(0, 100)) {
          const name = row.display_name || row.username || row.contact_phone;
          if (!name) continue;
          const focus =
            row.channel_id && row.key
              ? `&customer_channel=${encodeURIComponent(row.channel_id)}&customer_key=${encodeURIComponent(row.key)}`
              : "";
          out.push({
            label: name,
            sub: "",
            href: `/dashboard/customers?tab=customersLeads&view=contacts&q=${encodeURIComponent(name)}${focus}`,
            section: "customers",
          });
        }
      }
      if (tickets.status === "fulfilled") {
        const list = (tickets.value?.items ?? []) as { id?: string; subject?: string; status?: string }[];
        for (const row of list.slice(0, 100)) {
          if (!row.id) continue;
          out.push({
            label: row.subject || row.id,
            sub: row.status || "",
            href: `/dashboard/customers?tab=inbox&view=tickets&status=all&ticket=${encodeURIComponent(row.id)}`,
            section: "tickets",
          });
        }
      }
      setDynamic(out);
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const entries: SearchEntry[] = useMemo(() => {
    const staticEntries: SearchEntry[] = [];
    const kinds = t.ia.search.kinds;
    const settingsLabel = t.ia.sections.settings;
    const customersLabel = t.ia.sections.customers;
    const growthLabel = t.ia.sections.growth;
    const reportsLabel = t.ia.sections.reports;
    const connectionsHint = `${settingsLabel} · ${t.ia.tabs.connections}`;
    const aiHint = `${settingsLabel} · ${t.ia.tabs.aiAutomations}`;
    const billingHint = `${settingsLabel} · ${t.ia.tabs.planBilling}`;
    const withFeatureLabel = (key: string, keywords: string) => {
      const featureKey = TAB_FEATURE_LABELS[key];
      return `${keywords} ${featureKey ? t.ia.features[featureKey] : ""}`.trim();
    };

    for (const section of DASHBOARD_SECTIONS) {
      const label = t.ia.sections[section.key];
      staticEntries.push({
        label,
        hint: kinds.sections,
        keywords: `section ${label} ${keywordsFor(t, section.key)}`,
        href: section.href,
        section: "sections",
      });
      for (const tab of section.tabs) {
        const tabLabel = t.ia.tabs[tab.key];
        staticEntries.push({
          label: `${label} — ${tabLabel}`,
          hint: label,
          keywords: `tab ${label} ${tabLabel} ${tab.key} ${withFeatureLabel(
            tab.key,
            keywordsFor(t, tab.key),
          )}`,
          href: sectionHref(section.href, tab.key),
          section: "tabs",
        });
      }
    }
    for (const tab of SETTINGS_TABS) {
      const tabLabel = t.ia.tabs[tab.key];
      staticEntries.push({
        label: `${settingsLabel} — ${tabLabel}`,
        hint: settingsLabel,
        keywords: `settings ${tabLabel} ${tab.key} ${withFeatureLabel(
          tab.key,
          keywordsFor(t, tab.key),
        )}`,
        href: sectionHref("/dashboard/settings", tab.key === "accountTeam" ? undefined : tab.key),
        section: "settings",
      });
    }
    staticEntries.push(
      // Customers → Inbox sub-views are distinct destinations inside the tab.
      {
        label: t.ia.features.reviews,
        hint: customersLabel,
        keywords: `reviews inbox ${keywordsFor(t, "reviews")}`,
        href: "/dashboard/customers?tab=inbox&view=reviews",
        section: "tabs",
      },
      {
        label: t.ia.features.feedback,
        hint: customersLabel,
        keywords: `customer feedback ${keywordsFor(t, "feedback")}`,
        href: "/dashboard/customers?tab=inbox&view=customer-feedback",
        section: "tabs",
      },
      {
        label: t.ia.features.approvals,
        hint: customersLabel,
        keywords: `approvals ${keywordsFor(t, "approvals")}`,
        href: "/dashboard/customers?tab=inbox&view=approvals",
        section: "tabs",
      },
      {
        label: t.ia.features.tickets,
        hint: customersLabel,
        keywords: `tickets sla ${keywordsFor(t, "tickets")}`,
        href: "/dashboard/customers?tab=inbox&view=tickets",
        section: "tabs",
      },
      {
        label: t.ia.features.outbox,
        hint: customersLabel,
        keywords: `outbox sent ${keywordsFor(t, "outbox")}`,
        href: "/dashboard/customers?tab=inbox&view=outbox",
        section: "tabs",
      },
      // Growth → view-specific Foodics surfaces live in Content and Performance.
      {
        label: t.ia.features.foodics,
        hint: `${growthLabel} · ${t.ia.tabs.content}`,
        keywords: `foodics menu products ${keywordsFor(t, "foodics")}`,
        href: "/dashboard/growth?tab=content&view=foodics",
        section: "tabs",
      },
      {
        label: t.ia.foodicsOverview,
        hint: `${growthLabel} · ${t.ia.tabs.performance}`,
        keywords: `foodics analytics performance ${keywordsFor(t, "foodicsOverview")}`,
        href: "/dashboard/growth?tab=performance&view=foodics",
        section: "tabs",
      },
      // Reports → Monthly report sub-sections.
      {
        label: t.ia.features.reviewTopics,
        hint: `${reportsLabel} · ${t.ia.tabs.monthlyReport}`,
        keywords: `reports review topics ${keywordsFor(t, "reviewTopics")}`,
        href: "/dashboard/reports?tab=monthlyReport&section=review-topics",
        section: "tabs",
      },
      {
        label: t.ia.features.employeeMentions,
        hint: `${reportsLabel} · ${t.ia.tabs.monthlyReport}`,
        keywords: `reports employee mentions ${keywordsFor(t, "employeeMentions")}`,
        href: "/dashboard/reports?tab=monthlyReport&section=employee-mentions",
        section: "tabs",
      },
      // Settings → Connections channel and MCP destinations.
      {
        label: t.ia.features.whatsapp,
        hint: connectionsHint,
        keywords: `whatsapp connection settings ${keywordsFor(t, "whatsapp")}`,
        href: "/dashboard/settings?tab=connections&channel=whatsapp",
        section: "settings",
      },
      {
        label: t.ia.features.instagram,
        hint: connectionsHint,
        keywords: `instagram connection ${keywordsFor(t, "instagram")}`,
        href: "/dashboard/settings?tab=connections&channel=instagram",
        section: "settings",
      },
      {
        label: t.ia.features.facebook,
        hint: connectionsHint,
        keywords: `facebook connection ${keywordsFor(t, "facebook")}`,
        href: "/dashboard/settings?tab=connections&channel=facebook",
        section: "settings",
      },
      {
        label: t.ia.features.x,
        hint: connectionsHint,
        keywords: `x twitter connection ${keywordsFor(t, "x")}`,
        href: "/dashboard/settings?tab=connections&channel=x",
        section: "settings",
      },
      {
        label: "Foodics POS",
        hint: connectionsHint,
        keywords: `foodics pos connection branches settings ${keywordsFor(t, "foodics")}`,
        href: "/dashboard/settings?tab=connections&channel=foodics",
        section: "settings",
      },
      {
        label: t.nav.googleProfile,
        hint: connectionsHint,
        keywords: `google business profile ${keywordsFor(t, "googleBusiness")}`,
        href: "/dashboard/settings?tab=connections&view=google",
        section: "settings",
      },
      {
        label: t.ia.features.verification,
        hint: connectionsHint,
        keywords: `verification google ${keywordsFor(t, "verification")}`,
        href: "/dashboard/settings?tab=connections&view=verification",
        section: "settings",
      },
      {
        label: t.ia.features.apiMcp,
        hint: connectionsHint,
        keywords: `api mcp tokens ${keywordsFor(t, "apiMcp")}`,
        href: "/dashboard/settings?tab=connections&view=api",
        section: "settings",
      },
      // Settings → AI & automations sub-views.
      {
        label: t.ia.features.memory,
        hint: aiHint,
        keywords: `brand knowledge memory ${keywordsFor(t, "memory")}`,
        href: "/dashboard/settings?tab=aiAutomations&view=memory",
        section: "settings",
      },
      {
        label: t.ia.features.databank,
        hint: aiHint,
        keywords: `knowledge base databank ${keywordsFor(t, "databank")}`,
        href: "/dashboard/settings?tab=aiAutomations&view=databank",
        section: "settings",
      },
      {
        label: t.ia.features.businessIntake,
        hint: aiHint,
        keywords: `business intake ${keywordsFor(t, "businessIntake")}`,
        href: "/dashboard/settings?tab=aiAutomations&view=business-intake",
        section: "settings",
      },
      {
        label: t.ia.features.playground,
        hint: aiHint,
        keywords: `reviews playground ${keywordsFor(t, "playground")}`,
        href: "/dashboard/settings?tab=aiAutomations&view=playground",
        section: "settings",
      },
      // Settings → Plan & billing sub-views.
      {
        label: t.ia.features.billing,
        hint: billingHint,
        keywords: `billing invoices ${keywordsFor(t, "billing")}`,
        href: "/dashboard/settings?tab=planBilling&view=billing",
        section: "settings",
      },
      {
        label: t.ia.features.usage,
        hint: billingHint,
        keywords: `usage limits ${keywordsFor(t, "usage")}`,
        href: "/dashboard/settings?tab=planBilling&view=usage",
        section: "settings",
      },
      {
        label: t.ia.features.plans,
        hint: billingHint,
        keywords: `plans pricing upgrade ${keywordsFor(t, "plans")}`,
        href: "/dashboard/settings?tab=planBilling&view=plans",
        section: "settings",
      },
      {
        label: t.ia.features.credit,
        hint: billingHint,
        keywords: `ai credit balance ${keywordsFor(t, "credit")}`,
        href: "/dashboard/settings?tab=planBilling&view=credit",
        section: "settings",
      },
      {
        label: t.ia.features.topup,
        hint: billingHint,
        keywords: `top up credit ${keywordsFor(t, "topup")}`,
        href: "/dashboard/settings?tab=planBilling&view=topup",
        section: "settings",
      },
      // Global utilities.
      {
        label: t.nav.helpGuides,
        hint: kinds.actions,
        keywords: `help guides support ${keywordsFor(t, "help")}`,
        href: "/dashboard/help",
        section: "actions",
      },
      {
        label: t.header.notifications,
        hint: kinds.actions,
        keywords: `notifications alerts ${keywordsFor(t, "notifications")}`,
        href: "/dashboard/notifications",
        section: "actions",
      },
    );
    return staticEntries;
  }, [t]);

  const results = useMemo(() => {
    const kinds = t.ia.search.kinds;
    const keywords = t.ia.search.keywords;
    const translatedDynamic: SearchEntry[] = dynamic.map((item) => {
      const statuses = t.reviews.tickets.status as Record<string, string>;
      const rawSub =
        item.section === "tickets" && item.sub
          ? statuses[item.sub] || item.sub
          : item.sub;
      const fallback = kinds[item.section];
      const sub = rawSub || fallback;
      const extraKeywords =
        item.section === "branches"
          ? keywords.branchesDynamic
          : item.section === "customers"
            ? keywords.customersDynamic
            : keywords.ticketsDynamic;
      return {
        label: item.label,
        hint: sub,
        keywords: `${item.label} ${item.sub} ${sub} ${fallback} ${item.section} ${extraKeywords}`,
        href: item.href,
        section: item.section,
      };
    });
    const all: SearchEntry[] = [...entries, ...translatedDynamic];
    const q = query.trim().toLowerCase();
    if (!q) return all;
    return all.filter(
      (entry) =>
        entry.label.toLowerCase().includes(q) ||
        entry.keywords.toLowerCase().includes(q) ||
        entry.hint.toLowerCase().includes(q),
    );
  }, [entries, dynamic, query, t]);

  const go = (href: string) => {
    onClose();
    router.push(href);
  };

  return (
    <div
      className="fixed inset-0 z-[60] flex items-start justify-center bg-black/40 px-4 pt-[12vh]"
      onClick={onClose}
      role="presentation"
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={t.header.searchLabel}
        className="w-full max-w-lg overflow-hidden rounded-[8px] border border-deep-violet/[0.1] bg-white shadow-2xl dark:border-deep-violet/[0.15] dark:bg-ink"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center gap-2.5 border-b border-deep-violet/[0.08] px-4">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" className="h-4 w-4 shrink-0 text-ink/65 dark:text-fog/65" aria-hidden>
            <circle cx="11" cy="11" r="8" />
            <line x1="21" y1="21" x2="16.65" y2="16.65" />
          </svg>
          <input
            ref={inputRef}
            autoFocus
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setActive(0);
            }}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown") {
                e.preventDefault();
                setActive((a) => Math.min(a + 1, results.length - 1));
              } else if (e.key === "ArrowUp") {
                e.preventDefault();
                setActive((a) => Math.max(a - 1, 0));
              } else if (e.key === "Enter") {
                e.preventDefault();
                if (results[active]) go(results[active].href);
              } else if (e.key === "Escape") {
                onClose();
              }
            }}
            placeholder={t.header.search}
            aria-label={t.header.searchLabel}
            aria-expanded
            aria-controls="search-palette-list"
            role="combobox"
            aria-autocomplete="list"
            className="h-12 w-full bg-transparent text-[14px] text-ink outline-none placeholder:text-ink/65 dark:text-fog dark:placeholder:text-fog/65"
          />
          {query && (
            <button
              onClick={() => {
                setQuery("");
                setActive(0);
                inputRef.current?.focus();
              }}
              aria-label={t.common.dismiss}
              className="rounded p-1 text-ink/65 transition hover:text-ink/60 dark:text-fog/65 dark:hover:text-fog/60"
            >
              <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" className="h-3.5 w-3.5">
                <path d="M4 4l8 8M12 4l-8 8" strokeLinecap="round" />
              </svg>
            </button>
          )}
          <kbd className="hidden shrink-0 rounded border border-deep-violet/[0.1] bg-white px-1.5 py-0.5 text-[10px] font-medium text-deep-violet/75 sm:block dark:bg-ink">
            esc
          </kbd>
        </div>

        <div ref={listRef} id="search-palette-list" role="listbox" className="max-h-[50vh] overflow-y-auto p-1.5">
          {results.length === 0 ? (
            <p className="px-3 py-8 text-center text-[13px] text-ink/65 dark:text-fog/65">
              {t.ia.noMatches}
            </p>
          ) : (
            results.map((r, i) => (
              <button
                key={`${r.section}-${r.href}-${r.label}-${i}`}
                role="option"
                aria-selected={i === active}
                onMouseEnter={() => setActive(i)}
                onClick={() => go(r.href)}
                className={`flex w-full items-center gap-2.5 rounded-lg px-3 py-2.5 text-left outline-none transition ${
                  i === active ? "bg-deep-violet/[0.07]" : ""
                }`}
              >
                <span
                  className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-[10px] font-bold ${
                    r.section === "actions"
                      ? "bg-emerald/10 text-emerald-600"
                      : "bg-deep-violet/[0.07] text-deep-violet"
                  }`}
                  aria-hidden
                >
                  {r.section === "actions" ? "+" : r.label.slice(0, 1).toUpperCase()}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[13px] font-semibold text-ink dark:text-fog">
                    {r.label}
                  </span>
                  <span className="block truncate text-[10px] text-ink/65 dark:text-fog/65">
                    {r.hint || t.ia.search.kinds[r.section]}
                  </span>
                </span>
                {i === active && (
                  <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden className="h-3.5 w-3.5 shrink-0 text-deep-violet">
                    <path d="M6 4l4 4-4 4" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                )}
              </button>
            ))
          )}
        </div>

        <div className="hidden items-center gap-3 border-t border-deep-violet/[0.08] px-4 py-2 text-[10px] text-ink/65 sm:flex dark:text-fog/65">
          <span className="flex items-center gap-1">
            <kbd className="rounded border border-deep-violet/[0.1] px-1">↑↓</kbd> {t.ia.search.footer.navigate}
          </span>
          <span className="flex items-center gap-1">
            <kbd className="rounded border border-deep-violet/[0.1] px-1">↵</kbd> {t.ia.search.footer.open}
          </span>
          <span className="flex items-center gap-1">
            <kbd className="rounded border border-deep-violet/[0.1] px-1">esc</kbd> {t.ia.search.footer.close}
          </span>
        </div>
      </div>
    </div>
  );
}
