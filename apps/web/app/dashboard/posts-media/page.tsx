"use client";

import { Suspense, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import PublishedPosts from "@/components/dashboard/PublishedPosts";
import PublishComposer from "@/components/dashboard/publish/PublishComposer";
import GoogleLiveGallery from "@/components/dashboard/GoogleLiveGallery";
import RecommendationsPanel from "@/components/dashboard/RecommendationsPanel";
import FoodicsMenu from "@/components/integrations/FoodicsMenu";
import FoodicsProducts from "@/components/integrations/FoodicsProducts";
import { apiFetch } from "@/lib/api-rag";
import { useI18n } from "@/lib/i18n/I18nProvider";
import LogoLoader from "@/components/LogoLoader";

type View = "feed" | "compose";
type Tab = "posts" | "google" | "recommend" | "foodics";

function normalizeTab(v: string | null): Tab {
  if (v === "google") return "google";
  if (v === "recommend") return "recommend";
  if (v === "foodics" || v === "menu" || v === "products") return "foodics";
  return "posts";
}

function PostsMediaInner() {
  const { t } = useI18n();
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const [view, setView] = useState<View>("feed");
  const [tab, setTab] = useState<Tab>(() =>
    normalizeTab(searchParams.get("view") ?? searchParams.get("tab")),
  );
  const [scheduleDate, setScheduleDate] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  // The recommendation the draft came from: marked published only after the
  // post actually goes out, never when it is merely opened in the composer.
  const [draft, setDraft] = useState<{ id: string; caption: string } | null>(null);

  const changeTab = (next: Tab) => {
    setTab(next);
    const params = new URLSearchParams(searchParams.toString());
    if (pathname.startsWith("/dashboard/growth")) {
      params.set("tab", "content");
      params.set("view", next);
      router.replace(`/dashboard/growth?${params.toString()}`, { scroll: false });
    } else {
      params.set("tab", next);
      router.replace(`/dashboard/posts-media?${params.toString()}`, { scroll: false });
    }
  };

  if (view === "compose") {
    return (
      <div className="team-ui flex h-full flex-col bg-[var(--ui-page)]">
        <PublishComposer
          initialScheduleDate={scheduleDate}
          initialCaption={draft?.caption}
          onNotice={(text) => setNotice(text)}
          onPublished={() => {
            if (draft) {
              apiFetch(`/api/v1/recommendations/${encodeURIComponent(draft.id)}/published`, {
                method: "POST",
              }).catch(() => {
                /* the post went out; the idea's status can lag */
              });
            }
            setDraft(null);
            setScheduleDate(null);
            setView("feed");
            setTab("posts");
            changeTab("posts");
          }}
          onCancel={() => { setDraft(null); setScheduleDate(null); setView("feed"); }}
        />
      </div>
    );
  }

  return (
    <div className="team-ui flex h-full flex-col bg-[var(--ui-page)]">
      {notice && (
        <div className="shrink-0 px-4 pt-4 sm:px-6">
          <div className="w-full">
            <p role="status" className="flex items-start gap-2.5 rounded-[8px] border border-amber-500/30 bg-amber-50 px-4 py-3 text-[13px] font-medium text-amber-800 shadow-[0_12px_28px_-22px_rgba(61,29,110,0.45)] dark:border-amber-400/20 dark:bg-amber-400/10 dark:text-amber-300">
              <svg className="mt-0.5 h-4 w-4 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden>
                <circle cx="12" cy="12" r="9" />
                <path d="M12 11v5" strokeLinecap="round" />
                <path d="M12 8h.01" strokeLinecap="round" />
              </svg>
              <span>{notice}</span>
            </p>
          </div>
        </div>
      )}

      {/* Section switch - a compact segmented control, aligned with the
          content column so it reads as part of the page, not a floating bar. */}
      <div className="shrink-0 border-b border-ink/[0.06] bg-white px-4 py-2.5 sm:px-6 dark:border-fog/[0.06] dark:bg-ink">
        <div className="flex w-full">
          <nav aria-label="Posts and media views" className="flex items-center gap-1 rounded-[8px] bg-ink/[0.05] p-1 dark:bg-fog/[0.06]">
            {([
              {
                key: "posts",
                label: "Posts",
                icon: (
                  <svg className="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden>
                    <rect x="4" y="3" width="16" height="18" rx="2" />
                    <path d="M8 8h8M8 12h8M8 16h5" strokeLinecap="round" />
                  </svg>
                ),
              },
              {
                key: "google",
                label: "Live on Google",
                icon: (
                  <svg className="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden>
                    <rect x="3" y="4" width="18" height="16" rx="2" />
                    <circle cx="8.5" cy="9" r="1.5" />
                    <path d="M4 17l5-5 4 4 3-3 4 4" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                ),
              },
              {
                key: "recommend",
                label: "Recommended",
                icon: (
                  <svg className="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden>
                    <path d="M12 3l1.9 4.9 4.9 1.9-4.9 1.9L12 16.6l-1.9-4.9L5.2 9.8l4.9-1.9L12 3z" strokeLinejoin="round" />
                    <path d="M18.5 15.5l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8.8-2z" strokeLinejoin="round" />
                  </svg>
                ),
              },
              {
                key: "foodics",
                label: t.ia.menuProducts,
                icon: (
                  <svg className="h-4 w-4" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden>
                    <path d="M5 4h14v16H5z" strokeLinejoin="round" />
                    <path d="M8 8h8M8 12h8M8 16h5" strokeLinecap="round" />
                  </svg>
                ),
              },
            ] as const).map((item) => (
              <button
                key={item.key}
                type="button"
                onClick={() => changeTab(item.key)}
                aria-current={tab === item.key ? "page" : undefined}
                className={`flex items-center gap-2 rounded-[8px] px-5 py-2 text-[13px] font-bold transition duration-200 active:translate-y-0.5 active:scale-[0.98] focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-deep-violet/40 ${
                  tab === item.key
                    ? "bg-white text-deep-violet shadow-[0_8px_18px_-12px_rgba(61,29,110,0.55)] dark:bg-fog/10 dark:text-fog"
                    : "text-ink/65 hover:bg-ink/[0.03] hover:text-ink dark:text-fog/65"
                }`}
              >
                {item.icon}
                {item.label}
              </button>
            ))}
          </nav>
        </div>
      </div>

      {/* One scroll container for the whole page — no nested scrollbars.
          The posts tab is full-bleed on purpose: PublishedPosts paints its
          own header band (bg-white) edge-to-edge, matching the tabs band
          above; capping the wrapper made that band read as a floating card
          with page-grey margins on wide screens. The Google tab has no band
          and keeps the centered container. */}
      <div className="min-h-0 flex-1 overflow-y-auto">
        {tab === "posts" ? (
          <div className="pb-6">
            <PublishedPosts onPublish={(date) => { setScheduleDate(date ?? null); setView("compose"); }} />
          </div>
        ) : tab === "recommend" ? (
          <RecommendationsPanel
            onUseDraft={(recommendation) => {
              setDraft(recommendation);
              setScheduleDate(null);
              setView("compose");
            }}
          />
        ) : tab === "foodics" ? (
          <div className="mx-auto w-full max-w-[1320px] space-y-6 px-4 pb-24 pt-4 sm:px-6 sm:pt-6">
            <FoodicsProducts />
            <FoodicsMenu />
          </div>
        ) : (
          <div className="w-full px-4 pb-24 pt-4 sm:px-6 sm:pt-6">
            <GoogleLiveGallery />
          </div>
        )}
      </div>
    </div>
  );
}

export default function PostsMediaPage() {
  return (
    <Suspense fallback={<div className="flex h-full items-center justify-center"><LogoLoader size={32} /></div>}>
      <PostsMediaInner />
    </Suspense>
  );
}
