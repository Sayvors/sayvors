"use client";

import { useCallback, useEffect, useState } from "react";

import { apiFetch } from "@/lib/api-rag";
import PlanRequiredCard from "@/components/billing/PlanRequiredCard";
import { isEntitlementError } from "@/lib/entitlements";
import { useI18n } from "@/lib/i18n/I18nProvider";

/**
 * Foodics POS connection card (Settings -> Integrations).
 *
 * Shows the tenant's Foodics connection(s): connect (OAuth), disconnect
 * (revokes at Foodics and purges), status and the last error. The connect
 * button is flag-gated like every other provider entry point; an existing
 * connection keeps working when the flag is off.
 */

interface FoodicsConnection {
  id: string;
  provider: string;
  business_id: string | null;
  business_name: string | null;
  status: string;
  connected_at: string | null;
  last_sync_at: string | null;
  last_error: string | null;
}

const COPY = {
  en: {
    title: "Foodics POS",
    sub: "Connect your restaurant's Foodics account so the assistant knows your menu, branches, customers and orders.",
    connect: "Connect Foodics",
    connecting: "Opening Foodics…",
    disconnect: "Disconnect",
    reallyDisconnect: "Really disconnect?",
    cancel: "Cancel",
    connected: "Connected",
    needsReauth: "Reconnect needed",
    notConnected: "Not connected",
    sandbox: "This deployment uses the Foodics sandbox until the app is approved.",
    paused: "Foodics connections are paused on this deployment.",
    connectedNotice: "Foodics connected.",
    loadFail: "Could not load the Foodics connection.",
    connectFail: "Could not start the Foodics connection.",
    disconnectFail: "Could not disconnect Foodics.",
    errors: {
      access_denied: "Foodics access was declined.",
      missing_code: "Foodics did not return an authorization code.",
      invalid_state: "The connect session expired. Please try again.",
      token_exchange_failed: "Foodics rejected the connection.",
      provider_disabled: "Foodics connections are paused.",
      server_error: "Something went wrong connecting Foodics.",
    } as Record<string, string>,
  },
  ar: {
    title: "Foodics POS",
    sub: "اربط حساب Foodics لمطعمك ليعرف المساعد قائمتك وفروعك وعملاءك وطلباتك.",
    connect: "ربط Foodics",
    connecting: "جارٍ فتح Foodics…",
    disconnect: "فصل",
    reallyDisconnect: "فصل فعلاً؟",
    cancel: "إلغاء",
    connected: "متصل",
    needsReauth: "يحتاج إعادة ربط",
    notConnected: "غير متصل",
    sandbox: "هذا النشر يستخدم بيئة Foodics التجريبية حتى يتم اعتماد التطبيق.",
    paused: "ربط Foodics متوقف على هذا النشر.",
    connectedNotice: "تم ربط Foodics.",
    loadFail: "تعذّر تحميل اتصال Foodics.",
    connectFail: "تعذّر بدء ربط Foodics.",
    disconnectFail: "تعذّر فصل Foodics.",
    errors: {
      access_denied: "تم رفض الوصول إلى Foodics.",
      missing_code: "لم تُرجع Foodics رمز التفويض.",
      invalid_state: "انتهت جلسة الربط. حاول مجدداً.",
      token_exchange_failed: "رفضت Foodics الاتصال.",
      provider_disabled: "ربط Foodics متوقف.",
      server_error: "حدث خطأ أثناء ربط Foodics.",
    } as Record<string, string>,
  },
};

type Copy = (typeof COPY)["en"];

const FOCUS =
  "focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-[var(--ui-ink)]";

function initialNotice(copy: Copy): { kind: "ok" | "err"; text: string } | null {
  if (typeof window === "undefined") return null;
  const params = new URLSearchParams(window.location.search);
  if (params.get("foodics_connected")) {
    return { kind: "ok", text: copy.connectedNotice };
  }
  const code = params.get("foodics_error");
  if (code) {
    return { kind: "err", text: copy.errors[code] ?? copy.connectFail };
  }
  return null;
}

export default function FoodicsCard() {
  const { locale } = useI18n();
  const copy = COPY[locale === "ar" ? "ar" : "en"] as Copy;
  const enabled = process.env.NEXT_PUBLIC_FOODICS_CONNECT_ENABLED === "true";
  const [rows, setRows] = useState<FoodicsConnection[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [lockedFeature, setLockedFeature] = useState<string | null>(null);
  const [notice, setNotice] = useState(() => initialNotice(copy));
  const [confirmId, setConfirmId] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const data = await apiFetch("/api/v1/integrations/foodics");
      setRows(data as FoodicsConnection[]);
      setError(null);
    } catch (e) {
      if (isEntitlementError(e)) {
        setLockedFeature(e.feature ?? "integrations_api");
        setError(null);
      } else {
        setError(e instanceof Error ? e.message : copy.loadFail);
      }
      setRows([]);
    }
  }, [copy.loadFail]);

  useEffect(() => {
    void load();
  }, [load]);

  // A confirm that stays armed forever is a trap: reset it.
  useEffect(() => {
    if (!confirmId) return;
    const id = window.setTimeout(() => setConfirmId(null), 4000);
    return () => window.clearTimeout(id);
  }, [confirmId]);

  const connect = async () => {
    setBusy(true);
    setError(null);
    try {
      const data = (await apiFetch("/api/v1/integrations/foodics/connect", {
        method: "POST",
      })) as { authorize_url?: string };
      if (!data?.authorize_url) throw new Error(copy.connectFail);
      window.location.href = data.authorize_url;
    } catch (e) {
      setError(e instanceof Error ? e.message : copy.connectFail);
      setBusy(false);
    }
  };

  const disconnect = async (id: string) => {
    if (confirmId !== id) {
      setConfirmId(id);
      return;
    }
    setBusy(true);
    setError(null);
    setConfirmId(null);
    try {
      await apiFetch(`/api/v1/integrations/foodics/${encodeURIComponent(id)}`, {
        method: "DELETE",
      });
      setNotice(null);
      await load();
      // The branches surface on the same page listens for this and clears.
      window.dispatchEvent(new Event("foodics-connection-changed"));
    } catch (e) {
      setError(e instanceof Error ? e.message : copy.disconnectFail);
    } finally {
      setBusy(false);
    }
  };

  const statusLabel = (status: string) =>
    status === "active"
      ? copy.connected
      : status === "needs_reauth"
        ? copy.needsReauth
        : copy.notConnected;

  return (
    <section className="rounded-[8px] border border-ink/[0.07] bg-white p-4 dark:border-fog/[0.07] dark:bg-ink sm:p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="text-[14px] font-semibold text-ink dark:text-fog">{copy.title}</h3>
          <p className="mt-0.5 max-w-2xl text-[11.5px] leading-relaxed text-ink/65 dark:text-fog/65">
            {copy.sub}
          </p>
        </div>
        {rows && rows.length === 0 && (
          <span className="rounded-full bg-ink/[0.05] px-2 py-0.5 text-[10px] font-bold uppercase tracking-wide text-ink/65 dark:bg-fog/[0.06] dark:text-fog/65">
            {copy.notConnected}
          </span>
        )}
      </div>

      {notice && (
        <p
          role={notice.kind === "err" ? "alert" : "status"}
          className={`mt-3 rounded-[8px] px-3 py-2 text-[12px] font-semibold ring-1 ${
            notice.kind === "ok"
              ? "bg-emerald-50 text-emerald-700 ring-emerald-200"
              : "bg-red-50 text-red-700 ring-red-200"
          }`}
        >
          {notice.text}
        </p>
      )}
      {lockedFeature ? (
        <PlanRequiredCard feature={lockedFeature} compact className="mt-3" />
      ) : error && (
        <p role="alert" className="mt-3 rounded-[8px] bg-red-50 px-3 py-2 text-[12px] font-semibold text-red-700 ring-1 ring-red-200">
          {error}
        </p>
      )}

      {rows === null ? (
        <div className="mt-4 h-14 animate-pulse rounded-[8px] bg-[var(--ui-sunken)]" aria-hidden />
      ) : rows.length === 0 ? (
        <div className="mt-4">
          <button
            type="button"
            onClick={() => void connect()}
            disabled={busy || !enabled}
            className={`rounded-[8px] bg-deep-violet px-4 py-2 text-[12px] font-semibold text-white transition hover:bg-deep-violet/90 disabled:opacity-40 ${FOCUS}`}
          >
            {busy ? copy.connecting : copy.connect}
          </button>
          {!enabled && (
            <p className="mt-2 text-[11px] text-ink/65 dark:text-fog/65">{copy.paused}</p>
          )}
        </div>
      ) : (
        <ul className="mt-4 space-y-2">
          {rows.map((row) => (
            <li
              key={row.id}
              className="flex flex-wrap items-center gap-2 rounded-[8px] bg-ink/[0.03] px-3 py-2.5 dark:bg-fog/[0.05]"
            >
              <span
                aria-hidden
                className={`h-2 w-2 rounded-full ${
                  row.status === "active" ? "bg-emerald-500" : "bg-amber-500"
                }`}
              />
              <span className="min-w-0 flex-1">
                <span className="block truncate text-[12.5px] font-semibold text-ink dark:text-fog">
                  {row.business_name || "Foodics"}
                </span>
                <span className="block text-[11px] text-ink/65 dark:text-fog/65">
                  {statusLabel(row.status)}
                  {row.last_error ? ` · ${row.last_error.slice(0, 80)}` : ""}
                </span>
              </span>
              <button
                type="button"
                onClick={() => void disconnect(row.id)}
                disabled={busy}
                className={`rounded-[8px] border border-red-200 px-3 py-1.5 text-[11.5px] font-semibold text-red-600 transition hover:bg-red-50 disabled:opacity-40 dark:border-red-500/30 dark:text-red-400 dark:hover:bg-red-500/10 ${FOCUS}`}
              >
                {confirmId === row.id ? copy.reallyDisconnect : copy.disconnect}
              </button>
              {confirmId === row.id && (
                <button
                  type="button"
                  onClick={() => setConfirmId(null)}
                  className={`text-[11.5px] font-semibold text-ink/65 underline underline-offset-2 dark:text-fog/65 ${FOCUS}`}
                >
                  {copy.cancel}
                </button>
              )}
            </li>
          ))}
        </ul>
      )}

      <p className="mt-3 border-t border-ink/[0.06] pt-2 text-[10.5px] text-ink/65 dark:border-fog/[0.08] dark:text-fog/65">
        {copy.sandbox}
      </p>
    </section>
  );
}
