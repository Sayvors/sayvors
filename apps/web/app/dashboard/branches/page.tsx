"use client";

import Link from "next/link";
import { Suspense, useEffect, useState } from "react";

import LogoLoader from "@/components/LogoLoader";
import { SectionForbidden, useSectionAccess } from "@/components/dashboard/SectionGate";
import GoogleLiveGallery from "@/components/dashboard/GoogleLiveGallery";
import GoogleQuestionsCard from "@/components/dashboard/GoogleQuestionsCard";
import LocationsPage from "@/app/dashboard/locations/page";
import { apiFetch } from "@/lib/api-rag";
import { useLocationPosts } from "@/lib/location-posts";
import { useI18n } from "@/lib/i18n/I18nProvider";
import { sectionByKey } from "@/lib/dashboard-ia";

const SECTION = sectionByKey("branches");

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
  const access = useSectionAccess(SECTION);

  if (!access.roleAllowed) return <SectionForbidden />;

  return (
    <div className="team-ui flex h-full min-h-0 flex-col overflow-hidden bg-[var(--ui-page)]">
      <div className="shrink-0 px-4 pb-3 pt-3 sm:px-6 sm:pb-4 sm:pt-6">
        <div className="min-w-0">
          <h1 className="text-[18px] font-bold tracking-tight text-[var(--ui-text)] sm:text-[22px]">
            {t.ia.sections.branches}
          </h1>
          <p className="mt-0.5 hidden max-w-2xl text-[12px] leading-relaxed text-[var(--ui-ink-2)] sm:block sm:text-[13px]">
            {t.ia.subtitles?.branches ?? ""}
          </p>
        </div>
      </div>
      <div className="min-h-0 flex-1 overflow-hidden">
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
