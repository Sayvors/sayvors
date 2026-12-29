"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import Breadcrumbs from "@/components/Breadcrumbs";
import LogoLoader from "@/components/LogoLoader";
import AccountHero, { type ProfileImageKind } from "@/components/profile/AccountHero";
import AccountForm, { type AccountFormPatch } from "@/components/profile/AccountForm";
import ProfileLimits from "@/components/profile/ProfileLimits";
import ProfilePreferences from "@/components/profile/ProfilePreferences";
import ProfileStrength from "@/components/profile/ProfileStrength";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n/I18nProvider";
import { isLocaleCode } from "@/lib/i18n/locales";
import { profileCompletion } from "@/lib/profile-completion";
import {
  getProfile,
  getUsage,
  removeAvatar,
  removeCover,
  setAvatarSource,
  updatePreferences,
  updateProfile,
  uploadProfileImage,
  type AvatarSource,
  type Profile,
  type UsageItem,
} from "@/lib/api-profile";

export default function ProfilePage({
  embedded = false,
}: {
  /** Rendered inside Settings → Account & team: drop the page chrome and
   *  its own scroll container so the Settings page scrolls. */
  embedded?: boolean;
} = {}) {
  const { t, setLocale } = useI18n();
  const pf = t.profile;
  const { refreshAuth } = useAuth();
  const queryClient = useQueryClient();

  const profileQuery = useQuery({
    queryKey: ["profile", "me"] as const,
    queryFn: getProfile,
  });
  const usageQuery = useQuery({
    queryKey: ["profile", "usage"] as const,
    queryFn: () => getUsage().catch(() => ({ items: [], cached: false })),
  });

  const profile = profileQuery.data ?? null;
  const setProfile = (next: Profile) => queryClient.setQueryData(["profile", "me"], next);
  const usage = usageQuery.data?.items ?? [];
  const usageCached = Boolean(usageQuery.data?.cached);
  const loading = profileQuery.isPending;
  const usageLoading = usageQuery.isFetching;
  const error = profileQuery.isError
    ? profileQuery.error instanceof Error && profileQuery.error.message
      ? profileQuery.error.message
      : pf.loadFail
    : null;

  const [preferencesSaving, setPreferencesSaving] = useState(false);
  const [imageBusy, setImageBusy] = useState<"avatar" | "cover" | "source" | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const toastTimer = useRef<number | null>(null);

  const notify = useCallback((message: string) => {
    setToast(message);
    if (toastTimer.current) window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToast(null), 3200);
  }, []);

  useEffect(() => {
    return () => {
      if (toastTimer.current) window.clearTimeout(toastTimer.current);
    };
  }, []);

  const loadAll = useCallback(async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["profile", "me"] }),
      queryClient.invalidateQueries({ queryKey: ["profile", "usage"] }),
    ]);
  }, [queryClient]);

  async function refreshUsage() {
    try {
      await queryClient.fetchQuery({
        queryKey: ["profile", "usage"] as const,
        queryFn: () => getUsage(),
      });
    } catch (e) {
      notify(e instanceof Error && e.message ? e.message : pf.refreshFail);
    }
  }

  async function handleAccountSave(patch: AccountFormPatch): Promise<Profile> {
    const next = await updateProfile(patch);
    setProfile(next);
    notify(pf.savedAcct);
    // The header renders the same name and photo, so refresh its copy too.
    void refreshAuth();
    return next;
  }

  async function handlePreferences(theme: string, language: string): Promise<void> {
    setPreferencesSaving(true);
    try {
      const next = await updatePreferences(theme, language);
      setProfile(next);
      if (isLocaleCode(language)) setLocale(language, false);
      notify(pf.savedPrefs);
    } catch (e) {
      notify(e instanceof Error && e.message ? e.message : pf.prefsFail);
      throw e;
    } finally {
      setPreferencesSaving(false);
    }
  }

  async function handleImage(kind: ProfileImageKind, file: File): Promise<void> {
    setImageBusy(kind);
    try {
      const next = await uploadProfileImage(kind, file);
      setProfile(next);
      notify(kind === "avatar" ? pf.photoUpdated : pf.coverUpdated);
      if (kind === "avatar") void refreshAuth();
    } finally {
      setImageBusy(null);
    }
  }

  async function handleSelectSource(source: AvatarSource): Promise<void> {
    setImageBusy("source");
    try {
      const next = await setAvatarSource(source);
      setProfile(next);
      notify(pf.photoSwitched);
      void refreshAuth();
    } finally {
      setImageBusy(null);
    }
  }

  async function handleRemoveAvatar(): Promise<void> {
    setImageBusy("source");
    try {
      const next = await removeAvatar();
      setProfile(next);
      notify(pf.photoRemoved);
      void refreshAuth();
    } finally {
      setImageBusy(null);
    }
  }

  async function handleRemoveCover(): Promise<void> {
    setImageBusy("cover");
    try {
      const next = await removeCover();
      setProfile(next);
      notify(pf.coverRemoved);
    } finally {
      setImageBusy(null);
    }
  }

  if (loading) {
    return (
      <div className={embedded ? "" : "h-full overflow-y-auto"}>
        <div
          className={
            embedded
              ? "flex min-h-[240px] items-center justify-center p-6"
              : "flex min-h-[60vh] items-center justify-center p-6"
          }
        >
          <LogoLoader size={56} label={pf.loadingLabel} showText />
        </div>
      </div>
    );
  }

  if (error || !profile) {
    return (
      <div className={embedded ? "" : "h-full overflow-y-auto"}>
        <div
          className={
            embedded
              ? "w-full"
              : "w-full max-w-2xl px-4 py-4 sm:px-6 sm:py-6"
          }
        >
          <div
            role="alert"
            className="rounded-[8px] bg-white p-8 text-center shadow-[0_18px_44px_-30px_rgba(61,29,110,0.45)] ring-1 ring-red-200 dark:bg-[#1b1530]"
          >
            <h1 className="text-[17px] font-black text-ink dark:text-fog">{pf.loadFailTitle}</h1>
            <p className="mt-1 break-words text-[12px] text-ink/65 dark:text-fog/65">
              {error ?? pf.unknownErr}
            </p>
            <button
              type="button"
              onClick={() => void loadAll()}
              className="mt-5 rounded-[8px] bg-deep-violet px-5 py-2.5 text-[12px] font-bold text-white transition hover:bg-deep-violet/90 focus:outline-none focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-deep-violet/40 active:translate-y-0.5 active:scale-[0.98]"
            >
              {pf.tryAgain}
            </button>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className={embedded ? "" : "h-full overflow-y-auto"}>
      <div
        className={
          embedded
            ? "w-full space-y-4"
            : "w-full space-y-5 px-4 py-4 sm:px-6 sm:py-6"
        }
      >
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            {!embedded && (
              <Breadcrumbs items={[{ label: pf.crumbsDash, href: "/dashboard" }, { label: pf.crumbsAcct }]} />
            )}
            <h1
              className={
                embedded
                  ? "text-[18px] font-bold tracking-tight text-ink dark:text-fog sm:text-[20px]"
                  : "mt-2 text-[26px] font-black tracking-tight text-ink dark:text-fog sm:text-[30px]"
              }
            >
              {embedded ? t.nav.profile : pf.title}
            </h1>
            <p className="mt-0.5 max-w-xl text-[12.5px] leading-relaxed text-ink/65 dark:text-fog/65">
              {pf.sub}
            </p>
          </div>
          <button
            type="button"
            onClick={() => void loadAll()}
            className="inline-flex items-center gap-2 rounded-[8px] bg-white px-4 py-2.5 text-[12px] font-bold text-ink/65 shadow-[0_8px_20px_-14px_rgba(61,29,110,0.55)] ring-1 ring-ink/[0.08] transition hover:text-deep-violet focus:outline-none focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-deep-violet/40 active:translate-y-0.5 active:scale-[0.98] dark:bg-[#1b1530] dark:text-fog/65 dark:ring-white/[0.1]"
          >
            <svg
              viewBox="0 0 16 16"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.6"
              strokeLinecap="round"
              strokeLinejoin="round"
              className="h-3.5 w-3.5"
              aria-hidden
            >
              <path d="M13.5 8a5.5 5.5 0 1 1-1.6-3.9" />
              <path d="M13.5 2.5V5H11" />
            </svg>
            {pf.refresh}
          </button>
        </div>

        <AccountHero
          profile={profile}
          completion={profileCompletion(profile)}
          busy={imageBusy}
          onUpload={handleImage}
          onSelectSource={handleSelectSource}
          onRemoveAvatar={handleRemoveAvatar}
          onRemoveCover={handleRemoveCover}
        />

        <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_340px] lg:items-start">
          <div className="min-w-0 space-y-5">
            <AccountForm profile={profile} onSave={handleAccountSave} />
            <ProfilePreferences
              theme={profile.theme}
              language={profile.language}
              saving={preferencesSaving}
              onSave={handlePreferences}
            />
          </div>

          <aside className="min-w-0 space-y-5 lg:sticky lg:top-0">
            <ProfileStrength profile={profile} />
            <ProfileLimits
              items={usage}
              cached={usageCached}
              loading={usageLoading}
              onRefresh={() => void refreshUsage()}
            />
          </aside>
        </div>
      </div>

      {toast && (
        <div
          role="status"
          aria-live="polite"
          className="fixed bottom-5 left-1/2 z-50 -translate-x-1/2 rounded-full bg-ink px-4 py-2 text-[12px] font-semibold text-white shadow-lg"
        >
          {toast}
        </div>
      )}
    </div>
  );
}
