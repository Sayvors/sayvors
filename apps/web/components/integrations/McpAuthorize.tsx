"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Image from "next/image";
import Link from "next/link";
import { useSearchParams } from "next/navigation";

import LogoLoader from "@/components/LogoLoader";
import { apiFetch } from "@/lib/api-rag";
import { useAuth } from "@/lib/auth-context";
import { useI18n } from "@/lib/i18n/I18nProvider";
import { describeMcpScopes } from "@/lib/mcp-scopes";

const COPY = {
  en: {
    title: "{client} wants to access your Sayvors workspace",
    subtitle: "Review the access below before connecting.",
    signedIn: "Signed in as {workspace}",
    scopeIntro: "This app will be able to:",
    locationsTitle: "Locations this app can access",
    locationsHint:
      "Leave all unchecked to allow every location, or select specific locations below.",
    locationsAll: "All locations",
    locationsSelected: "{n} selected",
    deny: "Deny",
    working: "Connecting…",
    denyWorking: "Denying…",
    note: "You can disconnect it later in Settings → Connections. Access stops immediately.",
    loading: "Checking authorization request…",
    redirecting: "Redirecting to sign in…",
    errorTitle: "Could not continue",
    invalid:
      "This authorization request is invalid or expired. Return to the app and try connecting again.",
    permissionDenied: "Only the workspace owner can connect apps.",
    planInactive:
      "This workspace's Sayvors plan is expired or its free trial has ended. MCP access is paused until the workspace owner renews.",
    back: "Back to Sayvors",
  },
  ar: {
    title: "{client} يريد الربط بحسابك في Sayvors",
    subtitle: "راجع الصلاحيات أدناه قبل الموافقة.",
    signedIn: "مسجّل الدخول باسم {workspace}",
    scopeIntro: "سيتمكن هذا التطبيق من:",
    locationsTitle: "المواقع التي يمكن لهذا التطبيق الوصول إليها",
    locationsHint:
      "اتركها كلها غير محددة للسماح بجميع المواقع، أو اختر مواقع محددة أدناه.",
    locationsAll: "جميع المواقع",
    locationsSelected: "{n} محدد",
    deny: "رفض",
    working: "جارٍ الربط…",
    denyWorking: "جارٍ الرفض…",
    note: "يمكنك فصله لاحقاً من الإعدادات ← الاتصالات. يتوقف الوصول فوراً.",
    loading: "جارٍ التحقق من طلب التفويض…",
    redirecting: "جارٍ التحويل لتسجيل الدخول…",
    errorTitle: "تعذّر المتابعة",
    invalid: "طلب التفويض غير صالح أو منتهي. ارجع إلى التطبيق وحاول الربط مجدداً.",
    permissionDenied: "فقط مالك مساحة العمل يمكنه ربط التطبيقات.",
    planInactive:
      "انتهت خطة Sayvors لمساحة العمل هذه أو انتهت فترتها التجريبية المجانية. الوصول إلى MCP متوقف مؤقتاً حتى يجدد مالك مساحة العمل الاشتراك.",
    back: "العودة إلى Sayvors",
  },
};

function fillText(template: string, values: Record<string, string>): string {
  return template.replace(/\{(\w+)\}/g, (_, key: string) => values[key] ?? "");
}

interface ScopeChannel {
  id: string;
  name: string;
  platform: string;
  status: string;
}

interface AuthorizeInfo {
  client_name: string;
  scopes: string[];
  resource: string;
  issuer: string;
  workspace_name: string;
  channels?: ScopeChannel[];
}



export default function McpAuthorize() {
  const params = useSearchParams();
  const { user, loading: authLoading } = useAuth();
  const { locale } = useI18n();
  const copy = COPY[locale === "ar" ? "ar" : "en"];
  const [info, setInfo] = useState<AuthorizeInfo | null>(null);
  const localeKey = locale === "ar" ? "ar" : "en";
  const scopeCopy = useMemo(
    () => describeMcpScopes(info?.scopes, localeKey),
    [info?.scopes, localeKey],
  );
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<"allow" | "deny" | null>(null);
  const [redirecting, setRedirecting] = useState(false);
  const [selectedChannels, setSelectedChannels] = useState<string[]>([]);
  const requestStarted = useRef(false);

  const queryString = params.toString();
  const oauthPayload = useMemo(
    () => ({
      client_id: params.get("client_id") ?? "",
      redirect_uri: params.get("redirect_uri") ?? "",
      response_type: params.get("response_type") ?? "code",
      code_challenge: params.get("code_challenge") ?? "",
      code_challenge_method: params.get("code_challenge_method") ?? "S256",
      scope: params.get("scope") ?? "sayvors:read",
      resource: params.get("resource"),
      state: params.get("state"),
    }),
    [params],
  );

  // Unauthenticated users go through the normal Sayvors login and come back
  // to this exact consent URL (?next= only allows same-origin paths).
  useEffect(() => {
    if (authLoading || user) return;
    const next = `${window.location.pathname}${window.location.search}`;
    setRedirecting(true);
    window.location.replace(`/login?next=${encodeURIComponent(next)}`);
  }, [authLoading, user]);

  const loadInfo = useCallback(async () => {
    try {
      setLoading(true);
      const data = (await apiFetch(
        `/api/v1/mcp/oauth/authorize/info?${queryString}`,
      )) as AuthorizeInfo;
      setInfo(data);
      setError(null);
    } catch (e) {
      const message = e instanceof Error ? e.message : "";
      const ownerDenied =
        message.includes("Missing permission") ||
        message.toLowerCase().includes("workspace owner");
      setError(
        message.toLowerCase().includes("plan_inactive")
          ? copy.planInactive
          : ownerDenied
            ? copy.permissionDenied
            : message || copy.invalid,
      );
    } finally {
      setLoading(false);
    }
  }, [copy.invalid, copy.permissionDenied, queryString]);

  useEffect(() => {
    if (authLoading || !user) return;
    if (requestStarted.current) return;
    requestStarted.current = true;
    void loadInfo();
  }, [authLoading, loadInfo, user]);

  const decide = async (decision: "allow" | "deny") => {
    if (busy) return;
    setBusy(decision);
    setError(null);
    try {
      const result = (await apiFetch(
        "/api/v1/mcp/oauth/authorize/decision",
        {
          method: "POST",
          body: JSON.stringify({
            ...oauthPayload,
            decision,
            ...(decision === "allow" && selectedChannels.length
              ? { channel_scope: selectedChannels }
              : {}),
          }),
        },
      )) as { redirect_to?: string };
      if (!result.redirect_to) {
        setError(copy.invalid);
        setBusy(null);
        return;
      }
      window.location.assign(result.redirect_to);
    } catch (e) {
      const message = e instanceof Error ? e.message : "";
      setError(
        message.toLowerCase().includes("plan_inactive")
          ? copy.planInactive
          : message || copy.invalid,
      );
      setBusy(null);
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-[var(--ui-page)] px-4 py-10 font-sans text-ink dark:text-fog">
      <main className="w-full max-w-[440px]">
        <div className="rounded-[8px] border border-[var(--ui-line)] bg-white p-6 text-ink shadow-sm dark:border-fog/[0.1] dark:bg-ink dark:text-fog">
          <div className="flex items-center gap-3">
            <Image
              src="/Sayvors_Muse_Icon_512.png"
              alt="Sayvors"
              width={48}
              height={48}
              className="h-12 w-12 shrink-0 rounded-[8px] border border-ink/[0.08]"
              priority
            />
            <div className="min-w-0">
              <p className="text-[10px] font-bold uppercase tracking-[0.12em] text-ink/45 dark:text-fog/45">
                Sayvors
              </p>
              <p className="text-[13px] font-semibold text-ink dark:text-fog">
                {scopeCopy.badge}
              </p>
            </div>
          </div>

          {redirecting || authLoading ? (
            <div className="flex flex-col items-center gap-3 py-10 text-center">
              <LogoLoader size={24} />
              <p className="text-[12px] text-ink/50 dark:text-fog/50">
                {redirecting ? copy.redirecting : copy.loading}
              </p>
            </div>
          ) : !user ? null : loading ? (
            <div className="flex flex-col items-center gap-3 py-10 text-center">
              <LogoLoader size={24} />
              <p className="text-[12px] text-ink/50 dark:text-fog/50">
                {copy.loading}
              </p>
            </div>
          ) : error && !info ? (
            <>
              <h1 className="mt-5 text-[18px] font-bold tracking-tight">
                {copy.errorTitle}
              </h1>
              <p
                role="alert"
                className="mt-2 rounded-[8px] border border-red-200 bg-red-50 px-3 py-2.5 text-[12px] leading-relaxed text-red-700 dark:border-red-900/50 dark:bg-red-950/30 dark:text-red-300"
              >
                {error}
              </p>
              <Link
                href="/dashboard"
                className="mt-5 inline-flex rounded-[8px] border border-ink/[0.12] px-3.5 py-2 text-[12px] font-semibold text-ink/75 transition hover:border-ink/25 dark:border-fog/[0.16] dark:text-fog/75"
              >
                {copy.back}
              </Link>
            </>
          ) : info ? (
            <>
              <h1 className="mt-5 text-[18px] font-bold leading-snug tracking-tight">
                {fillText(copy.title, { client: info.client_name })}
              </h1>
              <p className="mt-1 text-[12.5px] leading-relaxed text-ink/55 dark:text-fog/55">
                {copy.subtitle}
              </p>
              <p className="mt-2 text-[11px] font-medium text-ink/45 dark:text-fog/45">
                {fillText(copy.signedIn, { workspace: info.workspace_name })}
              </p>

              <div className="mt-4 rounded-[8px] border border-ink/[0.07] bg-[var(--ui-sunken)] p-3.5 dark:border-fog/[0.1] dark:bg-fog/[0.04]">
                <p className="text-[11px] font-bold uppercase tracking-[0.08em] text-ink/55 dark:text-fog/55">
                  {copy.scopeIntro}
                </p>
                <ul className="mt-2 space-y-1.5">
                  {scopeCopy.lines.map((line) => (
                    <li
                      key={line}
                      className="flex items-start gap-2 text-[12.5px] leading-5 text-ink/75 dark:text-fog/75"
                    >
                      <span aria-hidden className="mt-[3px] text-deep-violet dark:text-violet-light">
                        ✓
                      </span>
                      <span>{line}</span>
                    </li>
                  ))}
                </ul>
                <p className="mt-3 border-t border-ink/[0.07] pt-2.5 text-[11.5px] leading-relaxed text-ink/50 dark:border-fog/[0.1] dark:text-fog/50">
                  {scopeCopy.note}
                </p>
              </div>

              {(info.channels?.length ?? 0) > 0 && (
                <div className="mt-4 rounded-[8px] border border-ink/[0.07] bg-[var(--ui-sunken)] p-3.5 dark:border-fog/[0.1] dark:bg-fog/[0.04]">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="text-[11px] font-bold uppercase tracking-[0.08em] text-ink/55 dark:text-fog/55">
                      {copy.locationsTitle}
                    </p>
                    <span className="rounded-full bg-ink/[0.05] px-2 py-0.5 text-[10px] font-semibold text-ink/55 dark:bg-fog/[0.08] dark:text-fog/60">
                      {selectedChannels.length
                        ? fillText(copy.locationsSelected, {
                            n: String(selectedChannels.length),
                          })
                        : copy.locationsAll}
                    </span>
                  </div>
                  <p className="mt-1 text-[11px] leading-relaxed text-ink/50 dark:text-fog/50">
                    {copy.locationsHint}
                  </p>
                  <div className="mt-2 grid max-h-40 gap-1.5 overflow-y-auto pe-1 sm:grid-cols-2">
                    {info.channels?.map((channel) => (
                      <label
                        key={channel.id}
                        className="flex cursor-pointer items-start gap-2 rounded-[8px] border border-ink/[0.08] bg-white p-2 dark:border-fog/[0.1] dark:bg-ink"
                      >
                        <input
                          type="checkbox"
                          checked={selectedChannels.includes(channel.id)}
                          onChange={(event) =>
                            setSelectedChannels((prev) =>
                              event.target.checked
                                ? [...new Set([...prev, channel.id])]
                                : prev.filter((id) => id !== channel.id),
                            )
                          }
                          className="mt-0.5 h-4 w-4 shrink-0 accent-[#3D1D6E] focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet/40"
                        />
                        <span className="min-w-0">
                          <span className="block truncate text-[11.5px] font-semibold text-ink dark:text-fog">
                            {channel.name}
                          </span>
                          <span className="block text-[9.5px] uppercase tracking-wide text-ink/40 dark:text-fog/40">
                            {channel.platform.replace("_", " ")} · {channel.status}
                          </span>
                        </span>
                      </label>
                    ))}
                  </div>
                </div>
              )}

              {error && (
                <p
                  role="alert"
                  className="mt-3 rounded-[8px] border border-red-200 bg-red-50 px-3 py-2 text-[11.5px] font-medium text-red-700 dark:border-red-900/50 dark:bg-red-950/30 dark:text-red-300"
                >
                  {error}
                </p>
              )}

              <div className="mt-5 flex flex-col gap-2 sm:flex-row-reverse">
                <button
                  type="button"
                  onClick={() => void decide("allow")}
                  disabled={!!busy}
                  className="flex-1 rounded-[8px] bg-deep-violet px-4 py-2.5 text-[12.5px] font-bold text-white transition hover:bg-deep-violet/90 focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet/40 disabled:opacity-50"
                >
                  {busy === "allow" ? copy.working : scopeCopy.allow}
                </button>
                <button
                  type="button"
                  onClick={() => void decide("deny")}
                  disabled={!!busy}
                  className="rounded-[8px] border border-ink/[0.12] bg-white px-4 py-2.5 text-[12.5px] font-semibold text-ink/70 transition hover:border-ink/25 dark:border-fog/[0.14] dark:bg-ink dark:text-fog/70 focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-ink/20 disabled:opacity-50"
                >
                  {busy === "deny" ? copy.denyWorking : copy.deny}
                </button>
              </div>

              <p className="mt-4 text-[11px] leading-relaxed text-ink/40 dark:text-fog/40">
                {copy.note}
              </p>
            </>
          ) : null}
        </div>
      </main>
    </div>
  );
}
