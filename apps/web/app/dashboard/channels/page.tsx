"use client";

import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { queryKeys } from "@/lib/query-keys";
import { useI18n } from "@/lib/i18n/I18nProvider";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { apiFetch } from "@/lib/api-rag";
import LogoLoader from "@/components/LogoLoader";
import MetaConnections from "@/components/channels/MetaConnections";
import XConnection from "@/components/channels/XConnection";
import WhatsAppUsageCard from "@/components/channels/WhatsAppUsageCard";
import PlatformMark from "@/components/channels/PlatformMark";
import LocationAiCard from "@/components/channels/google/LocationAiCard";
import FoodicsChannelCard from "@/components/integrations/FoodicsChannelCard";
import PlanRequiredCard from "@/components/billing/PlanRequiredCard";
import { useFeatureEnabled } from "@/lib/use-feature";
import { setActiveConnectImport } from "@/lib/connect-import";

const API = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
const X_ENABLED = process.env.NEXT_PUBLIC_X_CONNECT_ENABLED === "true";

interface ApiChannel {
  id: string;
  platform: string;
  display_name: string | null;
  status: string;
  created_at: string;
  source?: string | null;
  listing_id?: string | null;
}

/* ── Backend error bodies are JSON {"detail": "..."} — surface the real cause ── */
function errDetail(e: unknown, fallback: string): string {
  const msg = e instanceof Error ? e.message : String(e ?? "");
  try {
    const parsed = JSON.parse(msg) as { detail?: unknown };
    if (typeof parsed.detail === "string" && parsed.detail.trim()) {
      return parsed.detail.slice(0, 300);
    }
  } catch {
    /* not JSON — use the raw text */
  }
  const t = msg.trim();
  return (t || fallback).slice(0, 300);
}

function fill(s: string, vars: Record<string, string | number>): string {
  return Object.entries(vars).reduce(
    (out, [k, v]) => out.replaceAll(`{${k}}`, String(v)),
    s,
  );
}

function ConnectHub({ embedded = false }: { embedded?: boolean } = {}) {
  const params = useSearchParams();
  const { t } = useI18n();
  const ch = t.dashboard.channels;
  const queryClient = useQueryClient();
  const socialInboxAllowed = useFeatureEnabled("social_inbox");
  const [googleBusy, setGoogleBusy] = useState(false);
  const [banner, setBanner] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const [urlDismissed, setUrlDismissed] = useState(false);
  const [confirmGoogleDisconnect, setConfirmGoogleDisconnect] = useState(false);

  const connectedCount = params.get("google_connected");
  const reconnectedCount = params.get("google_reconnected");
  const googleError = params.get("google_error");
  const metaConnected = params.get("meta_connected");
  const metaError = params.get("meta_error");
  const metaNext = params.get("next");
  const discoveryError = params.get("discovery_error");
  const importSession = params.get("import_session");

  useEffect(() => {
    if (importSession) setActiveConnectImport(importSession);
  }, [importSession]);

  const googleErrorText = googleError
    ? {
        no_business_account: ch.googleErrors.noBusiness,
        accounts_unavailable: ch.googleErrors.noAccounts,
        permission_denied: ch.googleErrors.permissionDenied,
        no_locations_access: ch.googleErrors.noLocations,
        token_exchange_failed: ch.googleErrors.tokenFailed,
        invalid_state: ch.googleErrors.badState,
        missing_code: ch.googleErrors.noCode,
        access_denied: ch.googleErrors.denied,
      }[googleError] ?? fill(ch.banners.googleFailed, { code: googleError })
    : null;
  const metaErrorText = metaError
    ? {
        unknown_provider: ch.metaErrors.unknownProvider,
        provider_disabled: ch.metaErrors.providerPaused,
        token_exchange_failed: ch.metaErrors.tokenFailed,
        invalid_state: ch.metaErrors.badState,
        missing_code: ch.metaErrors.noCode,
        access_denied: ch.metaErrors.denied,
      }[metaError] ?? fill(ch.banners.metaFailed, { code: metaError })
    : null;

  const urlBanner = useMemo(() => {
    if (discoveryError) {
      return {
        kind: "err" as const,
        text: fill(ch.banners.discovery, { code: discoveryError }),
      };
    }
    if (metaConnected !== null) {
      if (metaConnected === "facebook" && metaNext === "instagram_select") {
        return { kind: "ok" as const, text: ch.banners.igConnected };
      }
      return {
        kind: "ok" as const,
        text:
          metaConnected === "facebook"
            ? ch.banners.fbConnected
            : metaConnected === "whatsapp"
              ? ch.banners.waConnected
              : fill(ch.banners.metaConnected, { provider: metaConnected }),
      };
    }
    if (metaErrorText) {
      return { kind: "err" as const, text: metaErrorText };
    }
    if (connectedCount !== null) {
      const added = Number(connectedCount) || 0;
      const healed = Number(reconnectedCount) || 0;
      if (added === 0 && healed > 0) {
        return { kind: "ok" as const, text: fill(ch.banners.googleReconnected, { count: healed }) };
      }
      const parts = [fill(ch.banners.googleConnected, { count: added })];
      if (healed > 0) parts.push(fill(ch.banners.googleReconnected, { count: healed }));
      return { kind: "ok" as const, text: parts.join(" ") };
    }
    if (googleErrorText) {
      return { kind: "err" as const, text: googleErrorText };
    }
    return null;
  }, [connectedCount, reconnectedCount, googleError, googleErrorText, metaConnected, metaError, metaErrorText, metaNext, discoveryError, ch]);
  const activeBanner = banner ?? (urlDismissed ? null : urlBanner);

  const dismissBanner = useCallback(() => {
    setBanner(null);
    setUrlDismissed(true);
    try {
      window.history.replaceState(null, "", "/dashboard/channels");
    } catch {
      /* history unavailable */
    }
  }, []);

  const connectGoogle = useCallback(async () => {
    setGoogleBusy(true);
    setBanner(null);
    try {
      const data = await apiFetch("/api/v1/channels/google/connect-ticket", { method: "POST" });
      const ticket = typeof data?.ticket === "string" ? data.ticket : "";
      if (!ticket) throw new Error(ch.actions.googleNotConfigured);
      window.location.href = `${API}/api/v1/channels/google/connect?ticket=${encodeURIComponent(ticket)}&next=/dashboard/channels`;
    } catch (e) {
      setBanner({ kind: "err", text: errDetail(e, ch.actions.googleStartFailed) });
      setGoogleBusy(false);
    }
  }, []);

  const disconnectGoogle = useCallback(async () => {
    setGoogleBusy(true);
    try {
      const res = await apiFetch("/api/v1/channels/google/disconnect", { method: "POST" });
      const count = typeof res?.disconnected === "number" ? res.disconnected : 0;
      setBanner({
        kind: "ok",
        text: fill(ch.actions.googleDisconnected, { count }),
      });
      setConfirmGoogleDisconnect(false);
      await queryClient.invalidateQueries();
    } catch (e) {
      setBanner({ kind: "err", text: errDetail(e, ch.actions.googleDisconnectFailed) });
    } finally {
      setGoogleBusy(false);
    }
  }, [queryClient]);

  type ChannelsData = {
    channels: ApiChannel[];
  };
  const channelsQuery = useQuery({
    queryKey: queryKeys.channels.list(100),
    queryFn: async (): Promise<ChannelsData> => {
      const data = await apiFetch("/api/v1/channels?limit=100&include_disconnected=true");
      return { channels: (data.channels ?? []) as ApiChannel[] };
    },
    staleTime: 30 * 1000,
  });
  const channels = channelsQuery.data?.channels ?? [];
  const loading = channelsQuery.isPending;

  const googleChannels = channels.filter((c) => c.platform === "google_reviews");
  const googleActive = googleChannels.filter((c) => c.status === "active");
  const googleExpired = googleChannels.filter((c) => c.status === "expired");
  const googleDisconnected = googleChannels.filter((c) => c.status === "disconnected");
  const hasGoogle = googleChannels.length > 0;
  const needsReconnect = googleExpired.length > 0 || (googleActive.length === 0 && googleDisconnected.length > 0);

  return (
    <div className={embedded ? "space-y-5" : "h-full overflow-y-auto p-4 pb-24 space-y-5 sm:p-6"}>
      <div className="w-full space-y-5">
      {!embedded && (
      <div>
        <h1 className="text-[20px] font-bold text-ink dark:text-fog">{ch.hub.title}</h1>
        <p className="mt-0.5 text-[13px] text-ink/65 dark:text-fog/65">
          {ch.hub.subtitle}
        </p>
      </div>
      )}

      {activeBanner && (
        <div
          className={`rounded-[8px] border p-3 text-[13px] ${
            activeBanner.kind === "ok"
              ? "border-emerald-200 bg-emerald-50 text-emerald-700"
              : "border-red-200 bg-red-50 text-red-700"
          }`}
        >
          <div className="flex items-center justify-between gap-3">
            <span>{activeBanner.text}</span>
            <button className="shrink-0 text-[12px] underline underline-offset-2" onClick={dismissBanner}>
              {t.common.dismiss}
            </button>
          </div>
        </div>
      )}

      {loading && <p className="text-[12px] text-ink/65 dark:text-fog/65">{ch.hub.loading}</p>}

      <section className="space-y-3">
        <h2 className="text-[15px] font-semibold text-ink dark:text-fog">
          {ch.hub.googleSection}
        </h2>
        <div className="rounded-[8px] border border-ink/[0.06] bg-white p-4 dark:border-fog/[0.06] dark:bg-ink">
          <div className="flex flex-wrap items-center gap-4">
            <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-[8px] border border-ink/[0.06] bg-white dark:border-fog/[0.08] dark:bg-ink">
              <PlatformMark platform="google_reviews" size={24} />
            </div>
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2">
                <p className="text-[14px] font-semibold text-ink dark:text-fog">Google Business Profile</p>
                <span className="rounded-full bg-[#1a73e8]/10 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-[#1a73e8] dark:bg-[#8ab4f8]/15 dark:text-[#8ab4f8]">
                  {ch.hub.official}
                </span>
                {googleActive.length > 0 && (
                  <span className="rounded-full bg-emerald-600/15 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-emerald-700 dark:text-emerald-300">
                    {fill(ch.hub.connectedN, { count: googleActive.length })}
                  </span>
                )}
                {googleExpired.length > 0 && (
                  <span className="rounded-full bg-amber-500/15 px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-amber-700 dark:text-amber-300">
                    {ch.hub.reconnect}
                  </span>
                )}
                {googleActive.length === 0 && googleDisconnected.length > 0 && (
                  <span className="rounded-full bg-ink/[0.06] px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-ink/65 dark:bg-fog/[0.08] dark:text-fog/65">
                    {ch.hub.disconnected}
                  </span>
                )}
              </div>
              <p className="text-[12px] text-ink/65 dark:text-fog/65">
                {ch.hub.googleDesc}
              </p>
              {needsReconnect && (
                <p className="mt-1 text-[11px] leading-snug text-amber-700 dark:text-amber-300">
                  {googleDisconnected.length > 0 && googleActive.length === 0
                    ? ch.hub.disconnectedMsg
                    : ch.hub.expiredMsg}
                </p>
              )}
            </div>
            <div className="flex shrink-0 flex-wrap items-center gap-2">
              {googleActive.length > 0 && (
                <button
                  onClick={() => setConfirmGoogleDisconnect(true)}
                  disabled={googleBusy}
                  className="min-h-8 rounded-lg border border-red-200 px-3 py-1.5 text-[12px] font-semibold text-red-600 transition hover:bg-red-50 disabled:opacity-50 dark:border-red-500/30 dark:text-red-400 dark:hover:bg-red-500/10"
                >
                  {ch.hub.disconnectGoogle}
                </button>
              )}
              <button
                onClick={() => void connectGoogle()}
                disabled={googleBusy}
                className="min-h-8 rounded-lg bg-deep-violet px-3 py-1.5 text-[12px] font-semibold text-white transition hover:bg-deep-violet/90 disabled:opacity-50"
              >
                {googleBusy ? (
                  <LogoLoader size={14} />
                ) : hasGoogle ? (
                  ch.hub.reconnectGoogle
                ) : (
                  ch.hub.connectGoogle
                )}
              </button>
            </div>
          </div>
        </div>

        {googleActive.length > 0 && (
          <div className="space-y-3">
            <h3 className="text-[13px] font-semibold text-ink dark:text-fog">{ch.hub.locationsTitle}</h3>
            {googleActive.map((c) => (
              <LocationAiCard
                key={c.id}
                channelId={c.id}
                name={c.display_name || ch.hub.businessLocation}
                bulkChannelIds={googleActive.map((x) => x.id)}
              />
            ))}
          </div>
        )}
      </section>

      <section className="space-y-3">
        <div>
          <h2 className="text-[15px] font-semibold text-ink dark:text-fog">{ch.hub.messagingTitle}</h2>
          <p className="text-[11px] text-ink/65 dark:text-fog/65">{ch.hub.messagingSub}</p>
        </div>
        {socialInboxAllowed === false ? (
          <PlanRequiredCard feature="social_inbox" />
        ) : (
          <>
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              <MetaConnections onNotice={(kind, text) => setBanner({ kind, text })} />
              {X_ENABLED && <XConnection />}
            </div>
            <WhatsAppUsageCard />
          </>
        )}
      </section>

      <hr className="border-ink/[0.06] dark:border-fog/[0.06]" />

      <FoodicsChannelCard />

      {confirmGoogleDisconnect && (
        <div
          role="alertdialog"
          aria-modal="true"
          aria-label="Confirm Google disconnect"
          className="fixed inset-0 z-50 flex items-center justify-center bg-ink/40 p-4"
        >
          <div className="w-full max-w-md rounded-[8px] border border-ink/[0.06] bg-white p-4 shadow-2xl dark:border-fog/[0.08] dark:bg-ink sm:p-5">
            <h2 className="text-[15px] font-bold text-ink dark:text-fog">{ch.hub.disconnectTitle}</h2>
            <p className="mt-2 text-[13px] leading-relaxed text-ink/60 dark:text-fog/60">
              {ch.hub.disconnectDesc}
            </p>
            <div className="mt-4 flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
              <button
                onClick={() => setConfirmGoogleDisconnect(false)}
                disabled={googleBusy}
                className="rounded-lg border border-ink/10 px-3.5 py-2 text-[12px] font-semibold text-ink/70 dark:border-fog/10 dark:text-fog/70"
              >
                {t.common.cancel}
              </button>
              <button
                onClick={() => void disconnectGoogle()}
                disabled={googleBusy}
                className="rounded-lg bg-red-600 px-3.5 py-2 text-[12px] font-semibold text-white transition hover:bg-red-700 disabled:opacity-50"
              >
                {googleBusy ? <LogoLoader size={14} /> : ch.hub.disconnectGoogle}
              </button>
            </div>
          </div>
        </div>
      )}
      </div>
    </div>
  );
}

export default function ChannelsPage({
  embedded = false,
}: {
  /** Rendered inside Settings → Connections: drop the hub's own page chrome
   *  and scroll container so the Settings page scrolls. */
  embedded?: boolean;
} = {}) {
  return (
    <Suspense>
      <ConnectHub embedded={embedded} />
    </Suspense>
  );
}
