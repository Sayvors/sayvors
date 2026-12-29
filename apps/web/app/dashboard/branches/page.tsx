"use client";

import Link from "next/link";
import { Suspense, useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useSearchParams } from "next/navigation";
import LogoLoader from "@/components/LogoLoader";
import SectionTabs from "@/components/dashboard/SectionTabs";
import { SectionForbidden, useSectionAccess } from "@/components/dashboard/SectionGate";
import GoogleLiveGallery from "@/components/dashboard/GoogleLiveGallery";
import GoogleQuestionsCard from "@/components/dashboard/GoogleQuestionsCard";
import LocationsPage from "@/app/dashboard/locations/page";
import { apiFetch } from "@/lib/api-rag";
import { useLocationPosts } from "@/lib/location-posts";
import { useI18n } from "@/lib/i18n/I18nProvider";
import {
  resolveTab,
  sectionByKey,
  sectionHref,
} from "@/lib/dashboard-ia";

const SECTION = sectionByKey("branches");

interface BranchSnapshot {
  id: string;
  name: string;
  address?: string;
  status: string;
  is_verified?: boolean | null;
}

function needsAttention(row: BranchSnapshot): boolean {
  return row.status !== "active" || row.is_verified === false;
}

/** Shared by the header tab dot and the Needs attention panel so the dot
 *  and the list can never disagree about what still needs action. */
function useAttentionBranches() {
  const query = useQuery({
    queryKey: ["branches", "needs-attention"],
    staleTime: 30 * 1000,
    queryFn: async (): Promise<BranchSnapshot[]> => {
      const data = await apiFetch("/api/v1/locations");
      const list = Array.isArray(data) ? data : [];
      return (list as BranchSnapshot[]).filter(needsAttention);
    },
  });
  return {
    rows: query.data ?? null,
    error: query.isError,
  };
}

function NeedsAttentionPanel({
  rows,
  error,
}: {
  rows: BranchSnapshot[] | null;
  error: boolean;
}) {
  const { t } = useI18n();

  if (error) {
    return (
      <p className="rounded-[8px] border border-red-200 bg-red-50 px-4 py-3 text-[12px] font-semibold text-red-700">
        {t.common.retry}
      </p>
    );
  }
  if (rows === null) {
    return (
      <div className="grid gap-3 sm:grid-cols-2" aria-hidden>
        {[0, 1].map((i) => (
          <div key={i} className="h-24 animate-pulse rounded-[8px] bg-ink/[0.04]" />
        ))}
      </div>
    );
  }
  if (rows.length === 0) {
    return (
      <p className="rounded-[8px] border border-dashed border-ink/[0.12] bg-white px-4 py-8 text-center text-[12.5px] text-ink/65 dark:border-fog/[0.12] dark:bg-[#1d1636] dark:text-fog/65">
        {t.ia.branchesAllClear ?? t.ia.sections.branches}
      </p>
    );
  }
  return (
    <ul className="grid gap-3 sm:grid-cols-2">
      {rows.map((row) => (
        <li
          key={row.id}
          className="rounded-[12px] border border-ink/[0.07] bg-white p-4 dark:border-fog/[0.07] dark:bg-[#1d1636]"
        >
          <p className="truncate text-[13px] font-bold text-ink dark:text-fog">{row.name || row.id}</p>
          <p className="mt-0.5 truncate text-[11.5px] text-ink/60 dark:text-fog/60">{row.address || ""}</p>
          <div className="mt-2 flex items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 rounded-full bg-amber-100 px-2 py-0.5 text-[10.5px] font-semibold text-amber-800 dark:bg-amber-900/30 dark:text-amber-300">
              <span className="h-1.5 w-1.5 rounded-full bg-amber-500" aria-hidden />
              {row.is_verified === false ? t.nav.verification : row.status}
            </span>
            <Link
              href={`/dashboard/branches?tab=allBranches&branch=${encodeURIComponent(row.id)}`}
              className="rounded-[8px] border border-ink/[0.1] px-2.5 py-1 text-[11px] font-semibold text-ink/75 transition hover:bg-ink/[0.04] dark:border-fog/[0.12] dark:text-fog/75 dark:hover:bg-fog/[0.06]"
            >
              {t.ia.openBranchProfile ?? t.dashboard.customers.openInbox}
            </Link>
          </div>
        </li>
      ))}
    </ul>
  );
}

function BranchPostsPanel({ branchId }: { branchId: string }) {
  const { t, locale } = useI18n();
  const { posts, error } = useLocationPosts();
  const branchPosts = (posts ?? []).filter((post) => post.listing_id === branchId);
  const dateLocale = locale === "ar" ? "ar-SA-u-nu-latn" : "en-US";

  return (
    <section className="rounded-[12px] border border-ink/[0.07] bg-white p-4 dark:border-fog/[0.07] dark:bg-[#1d1636]">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-[13.5px] font-bold text-ink dark:text-fog">
          {t.ia.profileContent.posts}
        </h3>
        <Link
          href="/dashboard/growth?tab=content&view=posts"
          className="rounded-[8px] border border-ink/[0.1] px-2.5 py-1 text-[11px] font-semibold text-ink/75 transition hover:bg-ink/[0.04] dark:border-fog/[0.12] dark:text-fog/75 dark:hover:bg-fog/[0.06]"
        >
          {t.ia.profileContent.openPosts}
        </Link>
      </div>
      {error ? (
        <p role="alert" className="mt-3 text-[12px] font-medium text-red-700 dark:text-red-300">
          {error}
        </p>
      ) : posts === null ? (
        <div className="mt-3 h-16 animate-pulse rounded-[8px] bg-ink/[0.04]" aria-hidden />
      ) : branchPosts.length === 0 ? (
        <p className="mt-3 text-[12px] text-ink/60 dark:text-fog/60">
          {t.ia.profileContent.noPosts}
        </p>
      ) : (
        <ul className="mt-3 divide-y divide-ink/[0.06] dark:divide-fog/[0.08]">
          {branchPosts.slice(0, 5).map((post) => {
            const when = post.published_at ?? post.scheduled_on ?? post.created_at;
            return (
              <li key={post.id} className="flex items-start justify-between gap-3 py-2 first:pt-0 last:pb-0">
                <div className="min-w-0">
                  <p className="truncate text-[12.5px] font-semibold text-ink dark:text-fog">
                    {post.title || post.business_name || "—"}
                  </p>
                  <p className="mt-0.5 text-[11px] text-ink/60 dark:text-fog/60">
                    {when ? new Date(when).toLocaleDateString(dateLocale) : ""}
                  </p>
                </div>
                <span className="shrink-0 rounded-full bg-ink/[0.05] px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-ink/65 dark:bg-fog/[0.08] dark:text-fog/65">
                  {post.status}
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

function BranchProfileContent({
  branchId,
  onOpenSpecialHours,
}: {
  branchId: string;
  onOpenSpecialHours: () => void;
}) {
  const { t } = useI18n();
  const [channelId, setChannelId] = useState<string | null>(null);
  const [channelsLoaded, setChannelsLoaded] = useState(false);

  // Google Q&A rows are scoped by the workspace channel id, while the branch
  // profile selects locations by listing id; resolve the pair once.
  useEffect(() => {
    let cancelled = false;
    setChannelsLoaded(false);
    setChannelId(null);
    apiFetch("/api/v1/channels?limit=100")
      .then((data) => {
        if (cancelled) return;
        const channels = Array.isArray(data?.channels)
          ? (data.channels as Array<{
              id?: string;
              platform?: string;
              listing_id?: string | null;
              status?: string;
            }>)
          : [];
        const match = channels.find(
          (channel) =>
            channel.platform === "google_reviews" &&
            (channel.listing_id === branchId || channel.id === branchId),
        );
        setChannelId(match?.id ?? null);
      })
      .catch(() => {
        if (!cancelled) setChannelId(null);
      })
      .finally(() => {
        if (!cancelled) setChannelsLoaded(true);
      });
    return () => {
      cancelled = true;
    };
  }, [branchId]);

  return (
    <section className="space-y-5">
      <div>
        <h3 className="mb-2 text-[11px] font-bold uppercase tracking-[0.12em] text-ink/60 dark:text-fog/60">
          {t.ia.profileContent.photos}
        </h3>
        <GoogleLiveGallery key={branchId} initialBranchId={branchId} />
      </div>

      <BranchPostsPanel branchId={branchId} />

      {channelsLoaded && channelId ? (
        <GoogleQuestionsCard channelId={channelId} />
      ) : channelsLoaded ? (
        <section className="rounded-[12px] border border-ink/[0.07] bg-white p-4 dark:border-fog/[0.07] dark:bg-[#1d1636]">
          <h3 className="text-[13.5px] font-bold text-ink dark:text-fog">
            {t.ia.profileContent.questions}
          </h3>
          <p className="mt-1 text-[12px] text-ink/60 dark:text-fog/60">
            {t.ia.profileContent.questionsUnavailable}
          </p>
        </section>
      ) : null}

      <section className="rounded-[12px] border border-ink/[0.07] bg-white p-4 dark:border-fog/[0.07] dark:bg-[#1d1636]">
        <h3 className="text-[13.5px] font-bold text-ink dark:text-fog">
          {t.ia.profileContent.temporaryClosure}
        </h3>
        <p className="mt-1 text-[12px] text-ink/60 dark:text-fog/60">
          {t.ia.profileContent.temporaryClosureHint}
        </p>
        <button
          type="button"
          onClick={onOpenSpecialHours}
          className="mt-3 rounded-[8px] border border-ink/[0.1] px-3 py-1.5 text-[11.5px] font-semibold text-ink/75 transition hover:bg-ink/[0.04] dark:border-fog/[0.12] dark:text-fog/75 dark:hover:bg-fog/[0.06]"
        >
          {t.ia.profileContent.openSpecialHours}
        </button>
      </section>
    </section>
  );
}

function BranchesInner() {
  const { t } = useI18n();
  const searchParams = useSearchParams();
  const access = useSectionAccess(SECTION);
  const attention = useAttentionBranches();
  const tab = resolveTab(SECTION.tabs, searchParams.get("tab"), "allBranches");

  if (!access.roleAllowed) return <SectionForbidden />;
  const tabs = SECTION.tabs.map((def) => ({
    key: def.key,
    label: t.ia.tabs[def.key],
    href: sectionHref(SECTION.href, def.key),
    active: tab === def.key,
    dot: def.key === "needsAttention" && (attention.rows?.length ?? 0) > 0,
    dotLabel: def.key === "needsAttention" ? t.ia.branchesNeedAttention : undefined,
  }));

  return (
    <div className="team-ui flex h-full min-h-0 flex-col overflow-hidden bg-[var(--ui-page)]">
      <div className="shrink-0 px-4 pb-3 pt-3 sm:px-6 sm:pb-4 sm:pt-6">
        <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-1">
          <div className="min-w-0">
            <h1 className="text-[18px] font-bold tracking-tight text-[var(--ui-text)] sm:text-[22px]">
              {t.ia.sections.branches}
            </h1>
            <p className="mt-0.5 hidden max-w-2xl text-[12px] leading-relaxed text-[var(--ui-ink-2)] sm:block sm:text-[13px]">
              {t.ia.subtitles?.branches ?? ""}
            </p>
          </div>
          <div className="min-w-0 flex-1 sm:flex-none">
            <SectionTabs
              tabs={tabs}
              ariaLabel={t.ia.sections.branches}
              className="mb-0"
            />
          </div>
        </div>
      </div>
      <div className="min-h-0 flex-1 overflow-hidden">
        {tab === "needsAttention" ? (
          <div className="h-full overflow-y-auto p-4 sm:p-6">
            <NeedsAttentionPanel rows={attention.rows} error={attention.error} />
          </div>
        ) : (
          <LocationsPage
            embedded
            showNetworkMap={false}
            extraTab={{
              key: "profile-content",
              label: t.ia.profileContent.title,
            }}
            extras={({ selectedId, isBulk, setActiveTab }) =>
              selectedId && !isBulk ? (
                <BranchProfileContent
                  branchId={selectedId}
                  onOpenSpecialHours={() => setActiveTab("special-hours")}
                />
              ) : (
                <p className="text-[12px] text-[var(--ui-ink-2)]">
                  {t.ia.profileContent.selectBranch}
                </p>
              )
            }
          />
        )}
      </div>
    </div>
  );
}

export default function BranchesPage() {
  return (
    <Suspense
      fallback={
        <div className="flex h-full items-center justify-center">
          <LogoLoader size={32} />
        </div>
      }
    >
      <BranchesInner />
    </Suspense>
  );
}
