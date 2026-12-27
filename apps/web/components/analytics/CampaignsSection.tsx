"use client";

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  cancelCampaign,
  createCampaign,
  duplicateCampaign,
  fetchCampaigns,
  type Campaign,
} from "@/lib/api-analytics";
import { getEntitlements } from "@/lib/api-billing";
import { isEntitlementError } from "@/lib/entitlements";
import { queryKeys } from "@/lib/query-keys";
import PlanRequiredCard from "@/components/billing/PlanRequiredCard";
import { useI18n } from "@/lib/i18n/I18nProvider";

const today = () => new Date().toISOString().slice(0, 10);
const plusDays = (days: number) => {
  const d = new Date();
  d.setDate(d.getDate() + days);
  return d.toISOString().slice(0, 10);
};

const FOCUS =
  "focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet";

/** Review-request campaigns: an action card that lives with the review work. */
export default function CampaignsSection() {
  const { t } = useI18n();
  const copy = t.growth.campaigns;
  const queryClient = useQueryClient();
  const query = useQuery({ queryKey: ["analytics", "campaigns"], queryFn: fetchCampaigns });
  const entitlementsQuery = useQuery({
    queryKey: queryKeys.billing.entitlements(),
    queryFn: getEntitlements,
    staleTime: 5 * 60 * 1000,
  });
  const [name, setName] = useState("");
  const [from, setFrom] = useState(plusDays(1));
  const [to, setTo] = useState(plusDays(5));
  const [template, setTemplate] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const reload = () => queryClient.invalidateQueries({ queryKey: ["analytics", "campaigns"] });

  async function create() {
    setBusy(true);
    setError(null);
    try {
      await createCampaign({
        name, from_date: from, to_date: to,
        message_template: template.trim() || null,
      });
      setName("");
      setTemplate("");
      await reload();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  async function act(id: string, action: "duplicate" | "cancel") {
    setBusy(true);
    setError(null);
    try {
      if (action === "duplicate") await duplicateCampaign(id);
      else await cancelCampaign(id);
      await reload();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  const campaigns: Campaign[] = query.data ?? [];
  const queryEntitlement = isEntitlementError(query.error) ? query.error : null;
  const actionEntitlement = isEntitlementError(error) ? error : null;
  const featureLocked =
    queryEntitlement?.feature ??
    actionEntitlement?.feature ??
    (entitlementsQuery.data && entitlementsQuery.data.features?.review_requests !== true
      ? "review_requests"
      : null);
  const inputClass =
    "mt-1 w-full rounded-[8px] border border-ink/[0.08] bg-white px-2 py-1.5 text-[12px] text-ink dark:border-fog/[0.1] dark:bg-ink dark:text-fog";

  if (entitlementsQuery.data && entitlementsQuery.data.features?.review_requests !== true) {
    return (
      <section
        aria-label={copy.title}
        className="rounded-[8px] border border-ink/[0.06] bg-white p-4 dark:border-fog/[0.06] dark:bg-ink"
      >
        <PlanRequiredCard feature="review_requests" compact />
      </section>
    );
  }

  return (
    <section
      aria-label={copy.title}
      className="rounded-[8px] border border-ink/[0.06] bg-white p-4 dark:border-fog/[0.06] dark:bg-ink"
    >
      <h3 className="text-[13px] font-semibold text-ink dark:text-fog">{copy.title}</h3>
      <p className="mt-0.5 text-[11px] text-ink/65 dark:text-fog/65">{copy.subtitle}</p>

      {featureLocked ? (
        <PlanRequiredCard feature={featureLocked} compact className="mt-3" />
      ) : null}

      <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <label className="text-[10px] font-semibold uppercase tracking-wide text-ink/65 dark:text-fog/65">
          {copy.name}
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            maxLength={120}
            className={`${inputClass} normal-case tracking-normal`}
          />
        </label>
        <label className="text-[10px] font-semibold uppercase tracking-wide text-ink/65 dark:text-fog/65">
          {copy.from}
          <input type="date" value={from} min={today()} onChange={(e) => setFrom(e.target.value)}
            className={`${inputClass} normal-case`} />
        </label>
        <label className="text-[10px] font-semibold uppercase tracking-wide text-ink/65 dark:text-fog/65">
          {copy.to}
          <input type="date" value={to} min={from} onChange={(e) => setTo(e.target.value)}
            className={`${inputClass} normal-case`} />
        </label>
        <div className="flex items-end">
          <button type="button" onClick={() => void create()} disabled={busy || !name.trim()}
            className={`w-full rounded-[8px] bg-deep-violet px-3 py-2 text-[12px] font-bold text-white transition hover:brightness-110 disabled:opacity-50 ${FOCUS}`}>
            {copy.create}
          </button>
        </div>
      </div>
      <label className="mt-3 block text-[10px] font-semibold uppercase tracking-wide text-ink/65 dark:text-fog/65">
        {copy.template}
        <input value={template} onChange={(e) => setTemplate(e.target.value)} maxLength={8000}
          placeholder="Hi {name} - {link}"
          className={`${inputClass} normal-case tracking-normal`} />
      </label>
      {error && !featureLocked ? (
        <p className="mt-2 text-[11px] text-red-600">
          {error instanceof Error ? error.message : String(error)}
        </p>
      ) : null}

      <ul className="mt-4 divide-y divide-ink/[0.06] dark:divide-fog/[0.06]">
        {campaigns.length === 0 ? (
          <li className="py-3 text-[11px] text-ink/65 dark:text-fog/65">{copy.empty}</li>
        ) : null}
        {campaigns.map((c) => (
          <li key={c.id} className="flex flex-wrap items-center gap-3 py-2.5">
            <div className="min-w-0 flex-1">
              <p className="truncate text-[12px] font-semibold text-ink dark:text-fog">
                {c.name}
                <span className="ml-2 rounded-full bg-ink/[0.06] px-1.5 py-0.5 text-[9px] font-bold uppercase text-ink/65 dark:bg-fog/[0.08] dark:text-fog/60">
                  {c.status === "cancelled" ? copy.cancelled : c.status}
                </span>
              </p>
              <p className="text-[10.5px] text-ink/65 dark:text-fog/65">{c.from_date} → {c.to_date}</p>
            </div>
            <div className="flex gap-3 text-[11px] text-ink/65 dark:text-fog/65">
              <span>{copy.sent}: <strong className="text-ink dark:text-fog">{c.sent_count}</strong></span>
              <span>{copy.clicked}: <strong className="text-ink dark:text-fog">{c.clicked_count}</strong></span>
              <span>{copy.reviewed}: <strong className="text-ink dark:text-fog">{c.reviewed_count}</strong></span>
              <span>{copy.rate}: <strong className="text-ink dark:text-fog">{c.conversion_rate ?? 0}%</strong></span>
            </div>
            {c.status !== "cancelled" ? (
              <div className="flex gap-2">
                <button type="button" onClick={() => void act(c.id, "duplicate")} disabled={busy}
                  className={`rounded-[8px] border border-ink/[0.12] px-2 py-1 text-[10px] font-bold text-ink transition hover:bg-ink/[0.04] disabled:opacity-50 dark:border-fog/[0.14] dark:text-fog ${FOCUS}`}>
                  {copy.duplicate}
                </button>
                <button type="button" onClick={() => void act(c.id, "cancel")} disabled={busy}
                  className={`rounded-[8px] border border-red-200 px-2 py-1 text-[10px] font-bold text-red-600 transition hover:bg-red-500/[0.06] disabled:opacity-50 ${FOCUS}`}>
                  {copy.cancel}
                </button>
              </div>
            ) : null}
          </li>
        ))}
      </ul>
    </section>
  );
}
