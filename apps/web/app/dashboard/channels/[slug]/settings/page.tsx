"use client";

import { useState, useRef, useEffect } from "react";
import { useQuery } from "@tanstack/react-query";
import { useParams } from "next/navigation";
import Link from "next/link";
import Breadcrumbs from "@/components/Breadcrumbs";
import { channels as channelCatalog } from "@/lib/channel-data";
import { fetchChannels, getAutoReply, updateAutoReply } from "@/lib/api-channels";
import { getProfile, updateResponseStyle, updateTypingIndicator } from "@/lib/api-profile";
import { ChannelLogo } from "@/components/dashboard/ChannelLogos";
import { useI18n } from "@/lib/i18n/I18nProvider";

function fill(s: string, vars: Record<string, string | number>): string {
  return Object.entries(vars).reduce(
    (out, [key, value]) => out.replaceAll(`{${key}}`, String(value)),
    s,
  );
}

function Toggle({
  label,
  desc,
  checked,
  onChange,
  disabled,
}: {
  label: string;
  desc: string;
  checked: boolean;
  onChange: () => void;
  disabled?: boolean;
}) {
  return (
    <div className="flex items-center justify-between rounded-[8px] border-2 border-white bg-white/80 p-4 sm:p-5">
      <div>
        <span className="text-[14px] font-semibold text-ink">{label}</span>
        <p className="mt-0.5 text-[12px] text-ink/60">{desc}</p>
      </div>
      <button
        onClick={onChange}
        disabled={disabled}
        className={`relative h-7 w-12 shrink-0 rounded-full transition disabled:cursor-not-allowed disabled:opacity-60 ${checked ? "bg-deep-violet" : "bg-ink/15"}`}
      >
        <span className={`absolute top-0.5 h-6 w-6 rounded-full bg-white shadow-md transition-transform ${checked ? "translate-x-[22px]" : "translate-x-0.5"}`} />
      </button>
    </div>
  );
}

export default function ChannelSettingsPage() {
  const { t, locale } = useI18n();
  const cs = t.channelHub.chanSettings;
  const params = useParams();
  const slug = params.slug as string;
  const channel = channelCatalog.find((c) => c.slug === slug);

  // Real connection state and settings for this platform, from the API.
  const channelsQuery = useQuery({
    queryKey: ["channels", "all"] as const,
    queryFn: fetchChannels,
  });
  const platform =
    slug === "whatsapp" ? "whatsapp" : slug === "instagram" ? "instagram" : slug === "facebook" ? "facebook" : slug;
  const platformChannels = (channelsQuery.data ?? []).filter((c) => c.platform === platform);
  const connected = platformChannels.length > 0;
  const primaryChannelId = platformChannels[0]?.id ?? null;

  const autoReplyQuery = useQuery({
    queryKey: ["channels", "autoreply", primaryChannelId] as const,
    queryFn: () => getAutoReply(primaryChannelId as string),
    enabled: !!primaryChannelId,
  });
  const [autoReplyBusy, setAutoReplyBusy] = useState(false);
  const [autoReplyError, setAutoReplyError] = useState<string | null>(null);
  const autoReply = autoReplyQuery.data?.enabled ?? false;
  async function toggleAutoReply(next: boolean) {
    if (!primaryChannelId || autoReplyBusy) return;
    setAutoReplyBusy(true);
    setAutoReplyError(null);
    try {
      await updateAutoReply(primaryChannelId, { enabled: next });
      await autoReplyQuery.refetch();
    } catch (e) {
      setAutoReplyError(e instanceof Error ? e.message : "Could not save auto-reply.");
    } finally {
      setAutoReplyBusy(false);
    }
  }

  const RESPONSE_STYLE_OPTIONS = [
    {
      value: "concise",
      label: cs.styleConciseLabel,
      desc: cs.styleConciseDesc,
    },
    {
      value: "human",
      label: cs.styleHumanLabel,
      desc: cs.styleHumanDesc,
    },
  ] as const;



  // Response style and typing indicator are real tenant-level settings
  // (per account, applying to every reply) — the rest of this page is still
  // display-only.
  const isWhatsApp = slug === "whatsapp";
  const [responseStyle, setResponseStyle] = useState<string>("concise");
  const [styleStatus, setStyleStatus] = useState<"idle" | "saving" | "saved" | "error">("idle");

  // Was local useState that persisted nothing, so the toggle looked real and
  // did nothing. Now backed by users.typing_indicator and read by the
  // consumer before it calls send_typing_indicator.
  const [typingIndicator, setTypingIndicator] = useState(true);
  const [typingStatus, setTypingStatus] = useState<"idle" | "saving" | "saved" | "error">("idle");

  const profileQuery = useQuery({
    queryKey: ["profile", "me"] as const,
    queryFn: getProfile,
  });
  const seededRef = useRef(false);
  useEffect(() => {
    const profile = profileQuery.data;
    if (!profile || seededRef.current) return;
    seededRef.current = true;
    setTypingIndicator(profile.typing_indicator !== false);
    if (isWhatsApp) {
      setResponseStyle(profile.response_style === "human" ? "human" : "concise");
    }
  }, [profileQuery.data, isWhatsApp]);

  async function toggleTypingIndicator(next: boolean) {
    if (typingStatus === "saving") return;
    const previous = typingIndicator;
    setTypingIndicator(next);
    setTypingStatus("saving");
    try {
      await updateTypingIndicator(next);
      setTypingStatus("saved");
      setTimeout(() => setTypingStatus("idle"), 2500);
    } catch {
      // Roll back so the switch never shows a state the server rejected.
      setTypingIndicator(previous);
      setTypingStatus("error");
      setTimeout(() => setTypingStatus("idle"), 4000);
    }
  }

  async function chooseResponseStyle(style: string) {
    if (style === responseStyle || styleStatus === "saving") return;
    const previous = responseStyle;
    setResponseStyle(style);
    setStyleStatus("saving");
    try {
      await updateResponseStyle(style);
      setStyleStatus("saved");
      setTimeout(() => setStyleStatus("idle"), 2500);
    } catch {
      setResponseStyle(previous);
      setStyleStatus("error");
      setTimeout(() => setStyleStatus("idle"), 4000);
    }
  }

  if (!channel) {
    return (
      <div className="flex h-full items-center justify-center p-6">
        <div className="text-center">
          <p className="text-[14px] text-ink/60">{cs.notFound}</p>
          <Link href="/dashboard/channels" className="mt-2 text-[12px] text-deep-violet hover:underline">
            {cs.backToChannels}
          </Link>
        </div>
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col bg-fog dark:bg-ink">
      {/* Header */}
      <div className="border-b border-deep-violet/10 bg-white px-4 sm:px-6 py-4">
        <Breadcrumbs
          items={[
            { label: cs.crumbsChannels, href: "/dashboard/channels" },
            { label: channel.name, href: `/dashboard/channels/${slug}` },
            { label: cs.crumbsSettings },
          ]}
        />
        <div className="mt-3 flex items-center gap-3 sm:gap-4">
          {/* Solid brand tile: the platform's own colour, no gradient. */}
          <div
            className="flex h-11 w-11 sm:h-12 sm:w-12 items-center justify-center rounded-[8px] shadow-md overflow-hidden"
            style={{
              background:
                slug === "whatsapp"
                  ? "#25D366"
                  : slug === "instagram"
                    ? "#E1306C"
                    : slug === "facebook"
                      ? "#1877F2"
                      : "#3D1D6E",
            }}
          >
            <ChannelLogo channel={slug} className="h-7 w-7 sm:h-8 sm:w-8" />
          </div>
          <div>
            <h1 className="text-[18px] sm:text-[20px] font-bold text-ink">{fill(cs.titleSuffix, { name: channel.name })}</h1>
            <p className="text-[12px] sm:text-[13px] text-ink/60">
              {connected ? cs.connected : cs.notConnected} &middot; {cs.configureChannel}
            </p>
          </div>
        </div>
      </div>

      {/* Content */}
      <div className="flex-1 overflow-y-auto p-4 sm:p-6">
        <div className="w-full max-w-2xl space-y-6">

          {/* ── Response Style (WhatsApp only) ── */}
          {isWhatsApp && (
            <>
              <div className="border-t border-deep-violet/10" />
              <section>
                <div className="mb-1 flex items-center justify-between">
                  <h2 className="text-[15px] font-bold text-ink">{cs.respStyleTitle}</h2>
                  {styleStatus === "saving" && (
                    <span className="text-[12px] text-ink/65">{cs.saving}</span>
                  )}
                  {styleStatus === "saved" && (
                    <span className="text-[12px] font-semibold text-emerald-600">
                      {cs.saved}
                    </span>
                  )}
                  {styleStatus === "error" && (
                    <span className="text-[12px] font-semibold text-red-600">
                      {cs.saveError}
                    </span>
                  )}
                </div>
                <p className="mb-4 text-[13px] text-ink/60">
                  {cs.respStyleSub}
                </p>
                <div className="space-y-3">
                  {RESPONSE_STYLE_OPTIONS.map((opt) => {
                    const selected = responseStyle === opt.value;
                    return (
                      <button
                        key={opt.value}
                        onClick={() => chooseResponseStyle(opt.value)}
                        disabled={styleStatus === "saving"}
                        className={`flex w-full items-start gap-3 rounded-[8px] border-2 p-4 text-left transition disabled:opacity-70 ${
                          selected
                            ? "border-deep-violet bg-white shadow-md shadow-deep-violet/10"
                            : "border-white bg-white/80 hover:border-deep-violet/20 hover:bg-white"
                        }`}
                      >
                        <span
                          className={`mt-0.5 flex h-5 w-5 shrink-0 items-center justify-center rounded-full border-2 ${
                            selected ? "border-deep-violet" : "border-ink/25"
                          }`}
                        >
                          {selected && <span className="h-2.5 w-2.5 rounded-full bg-deep-violet" />}
                        </span>
                        <span className="min-w-0">
                          <span className="block text-[14px] font-semibold text-ink">{opt.label}</span>
                          <span className="mt-0.5 block text-[12px] text-ink/60">{opt.desc}</span>
                        </span>
                      </button>
                    );
                  })}
                </div>
                {responseStyle === "human" && (
                  <div className="mt-3 rounded-[8px] border border-amber-300/60 bg-amber-50 px-4 py-3 text-[12px] leading-relaxed text-amber-800">
                    ⚠️ {cs.humanWarn}
                  </div>
                )}
              </section>
            </>
          )}

          {/* ── Divider ── */}
          <div className="border-t border-deep-violet/10" />

          {/* ── General Settings ── */}
          <section>
            <h2 className="mb-1 text-[15px] font-bold text-ink">{cs.generalTitle}</h2>
            <p className="mb-4 text-[13px] text-ink/60">{cs.generalSub}</p>
            <div className="space-y-3">
              <Toggle
                label={cs.autoReply}
                desc={
                  primaryChannelId
                    ? cs.autoReplyDesc
                    : "Connect this channel first to change auto-reply."
                }
                checked={autoReply}
                disabled={!primaryChannelId || autoReplyBusy || autoReplyQuery.isPending}
                onChange={() => void toggleAutoReply(!autoReply)}
              />
              <Toggle label={cs.typing} desc={cs.typingDesc} checked={typingIndicator} disabled={typingStatus === "saving"} onChange={() => toggleTypingIndicator(!typingIndicator)} />
            </div>
            {autoReplyError && (
              <p role="alert" className="mt-2 text-[12px] font-semibold text-red-600">
                {autoReplyError}
              </p>
            )}
          </section>

          {/* ── Divider ── */}
          <div className="border-t border-deep-violet/10" />

          {/* ── Connection Status ── */}
          <section>
            <h2 className="mb-1 text-[15px] font-bold text-ink">{cs.connTitle}</h2>
            <p className="mb-4 text-[13px] text-ink/60">{cs.connSub}</p>
            <div className="rounded-[8px] border-2 border-white bg-white/80 p-4 sm:p-5">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-3">
                  <span className={`h-3 w-3 rounded-full ${connected ? "bg-emerald-500" : "bg-ink/20"}`} />
                  <div>
                    <span className={`text-[14px] font-semibold ${connected ? "text-emerald-600" : "text-ink/65"}`}>
                      {channelsQuery.isPending
                        ? "…"
                        : connected
                          ? cs.connected
                          : cs.disconnected}
                    </span>
                    <p className="text-[11px] text-ink/65">
                      {connected ? cs.connOk : cs.connNeed}
                      {platformChannels.length > 1 ? ` · ${platformChannels.length} branches` : ""}
                    </p>
                  </div>
                </div>
                {channelsQuery.isSuccess && !connected && (
                  <Link
                    href="/dashboard/channels"
                    className="rounded-[8px] bg-deep-violet px-4 py-2 text-[12px] font-bold text-white shadow-md shadow-deep-violet/25 transition hover:bg-deep-violet/90 active:scale-[0.98]"
                  >
                    {cs.connectBtn}
                  </Link>
                )}
              </div>
            </div>
          </section>

          {/* Spacer for footer */}
          <div className="h-4" />
        </div>
      </div>

      {/* Footer */}
      <div className="flex items-center justify-between border-t border-deep-violet/10 bg-white px-4 sm:px-6 py-3 sm:py-4">
        <Link
          href={`/dashboard/channels/${slug}`}
          className="rounded-[8px] border-2 border-ink/10 px-4 sm:px-5 py-2 sm:py-2.5 text-[12px] sm:text-[13px] font-semibold text-ink/60 transition hover:bg-ink/[0.03] hover:text-ink"
        >
          {t.common.back}
        </Link>
        {/* Every setting on this page saves as you change it. */}
        <span className="text-[11.5px] font-medium text-ink/65">
          {locale === "ar" ? "تُحفظ التغييرات تلقائياً" : "Changes save automatically"}
        </span>
      </div>
    </div>
  );
}
