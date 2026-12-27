"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

import { apiFetch } from "@/lib/api-rag";
import PlanRequiredCard from "@/components/billing/PlanRequiredCard";
import { isEntitlementError } from "@/lib/entitlements";
import { useI18n } from "@/lib/i18n/I18nProvider";

/**
 * Foodics branches -> Sayvors locations.
 *
 * One row per Foodics branch with a location picker, a suggested match (only
 * a suggestion until saved) and a per-row save. Mapping is always manual or
 * explicitly confirmed - never auto-committed - because a wrong branch sends
 * a customer's order context to the wrong place.
 */

interface Branch {
  id: string;
  name: string;
  reference: string | null;
  phone: string | null;
  channel_id: string | null;
}

interface Channel {
  id: string;
  display_name: string | null;
  platform: string;
  status: string;
}

const COPY = {
  en: {
    title: "Branches",
    sub: "Match each Foodics branch to the Sayvors location it belongs to. Orders and customers then land on the right branch.",
    search: "Search branches…",
    notConnected: "Connect Foodics above to load your branches.",
    empty: "No branches found in this Foodics account.",
    noMatch: "No branch matches that search.",
    loadFail: "Could not load the branches.",
    retry: "Retry",
    unmapped: "Not mapped",
    mapped: "Mapped",
    suggested: "Suggested",
    pick: "Choose a location",
    notMapped: "Not mapped",
    save: "Save",
    saving: "Saving…",
    saved: "Saved",
    saveFail: "Could not save the mapping.",
    suggest: "Suggest matches",
    suggestionNote: "Suggestions are by branch name only - review them, then Save.",
    autoMatched: "{n} suggested.",
    noneSuggested: "No name matches found.",
    reference: "Ref {ref}",
    channels: "{n} locations",
    filterHint: "Only connected Google locations can be mapped.",
  },
  ar: {
    title: "الفروع",
    sub: "طابق كل فرع Foodics مع موقع Sayvors الذي ينتمي إليه. تصل الطلبات والعملاء إلى الفرع الصحيح.",
    search: "ابحث في الفروع…",
    notConnected: "اربط Foodics أعلاه لتحميل فروعك.",
    empty: "لا توجد فروع في حساب Foodics هذا.",
    noMatch: "لا يوجد فرع يطابق البحث.",
    loadFail: "تعذّر تحميل الفروع.",
    retry: "إعادة المحاولة",
    unmapped: "غير مطابق",
    mapped: "مطابق",
    suggested: "مقترح",
    pick: "اختر موقعاً",
    notMapped: "غير مطابق",
    save: "حفظ",
    saving: "جارٍ الحفظ…",
    saved: "تم الحفظ",
    saveFail: "تعذّر حفظ المطابقة.",
    suggest: "اقترح المطابقات",
    suggestionNote: "الاقتراحات حسب اسم الفرع فقط — راجعها ثم احفظ.",
    autoMatched: "{n} مقترح.",
    noneSuggested: "لا توجد مطابقات بالأسماء.",
    reference: "المرجع {ref}",
    channels: "{n} موقعاً",
    filterHint: "يمكن مطابقة مواقع Google المتصلة فقط.",
  },
};

type Copy = (typeof COPY)["en"];

const FOCUS =
  "focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-[var(--ui-ink)]";

/** Loose name match: lowercase, drop the noise words, compare token sets. */
function suggestChannel(branchName: string, channels: Channel[]): string | null {
  const normalize = (value: string) =>
    value
      .toLowerCase()
      .replace(/[^a-z0-9\u0600-\u06ff ]/g, " ")
      .replace(/\b(branch|فرع|store|shop|sayvors|foodics)\b/g, " ")
      .split(/\s+/)
      .filter(Boolean);
  const branchTokens = new Set(normalize(branchName));
  let best: { id: string; score: number } | null = null;
  for (const channel of channels) {
    const name = channel.display_name || "";
    if (!name) continue;
    const channelTokens = normalize(name);
    if (channelTokens.length === 0) continue;
    const hits = channelTokens.filter((tok) => branchTokens.has(tok)).length;
    const score = hits / channelTokens.length;
    if (score > 0 && (!best || score > best.score)) best = { id: channel.id, score };
  }
  return best ? best.id : null;
}

export default function FoodicsBranches() {
  const { locale } = useI18n();
  const copy = COPY[locale === "ar" ? "ar" : "en"] as Copy;
  const [branches, setBranches] = useState<Branch[] | null>(null);
  const [channels, setChannels] = useState<Channel[]>([]);
  const [connected, setConnected] = useState<boolean | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [lockedFeature, setLockedFeature] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [suggested, setSuggested] = useState<Set<string>>(new Set());
  const [saving, setSaving] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const [suggestNote, setSuggestNote] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      const [branchData, channelData] = await Promise.all([
        apiFetch("/api/v1/integrations/foodics/branches") as Promise<{
          connected: boolean;
          branches: Branch[];
        }>,
        apiFetch("/api/v1/channels?limit=100") as Promise<{ channels?: Channel[] }>,
      ]);
      setConnected(branchData.connected);
      setBranches(branchData.branches ?? []);
      const draftsFromServer: Record<string, string> = {};
      for (const b of branchData.branches ?? []) {
        if (b.channel_id) draftsFromServer[b.id] = b.channel_id;
      }
      setDrafts(draftsFromServer);
      setSuggested(new Set());
      setChannels(
        (channelData.channels ?? []).filter(
          (c) => c.platform === "google_reviews" && c.status === "active",
        ),
      );
    } catch (e) {
      setBranches(null);
      if (isEntitlementError(e)) {
        setLockedFeature(e.feature ?? "integrations_api");
        setError(null);
      } else {
        setError(e instanceof Error ? e.message : copy.loadFail);
      }
    }
  }, [copy.loadFail]);

  useEffect(() => {
    void load();
  }, [load]);

  // Disconnecting Foodics on the same page must empty this list too.
  useEffect(() => {
    const onChange = () => void load();
    window.addEventListener("foodics-connection-changed", onChange);
    return () => window.removeEventListener("foodics-connection-changed", onChange);
  }, [load]);

  const visible = useMemo(() => {
    const rows = branches ?? [];
    const needle = query.trim().toLowerCase();
    if (!needle) return rows;
    return rows.filter(
      (b) =>
        b.name.toLowerCase().includes(needle) ||
        (b.reference ?? "").toLowerCase().includes(needle),
    );
  }, [branches, query]);

  const channelName = (id: string) =>
    channels.find((c) => c.id === id)?.display_name || id.slice(0, 8);

  const isDirty = (branch: Branch) =>
    (drafts[branch.id] ?? "") !== (branch.channel_id ?? "");

  const suggestAll = () => {
    const next = { ...drafts };
    const found = new Set<string>();
    for (const branch of branches ?? []) {
      if (next[branch.id]) continue; // never overwrite an existing choice
      const match = suggestChannel(branch.name, channels);
      if (match) {
        next[branch.id] = match;
        found.add(branch.id);
      }
    }
    setDrafts(next);
    setSuggested(found);
    setSuggestNote(
      found.size
        ? copy.autoMatched.replace("{n}", String(found.size))
        : copy.noneSuggested,
    );
  };

  const save = async (branch: Branch) => {
    const channelId = drafts[branch.id] || null;
    setSaving(branch.id);
    setSaved(null);
    setError(null);
    try {
      await apiFetch(`/api/v1/integrations/foodics/branches/${encodeURIComponent(branch.id)}`, {
        method: "PUT",
        body: JSON.stringify({ channel_id: channelId, branch_name: branch.name }),
      });
      setBranches((rows) =>
        (rows ?? []).map((b) => (b.id === branch.id ? { ...b, channel_id: channelId } : b)),
      );
      setSuggested((prev) => {
        const next = new Set(prev);
        next.delete(branch.id);
        return next;
      });
      setSaved(branch.id);
    } catch (e) {
      setError(e instanceof Error ? e.message : copy.saveFail);
    } finally {
      setSaving(null);
    }
  };

  return (
    <section className="rounded-[8px] border border-ink/[0.07] bg-white p-4 dark:border-fog/[0.07] dark:bg-ink sm:p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="text-[14px] font-semibold text-ink dark:text-fog">{copy.title}</h3>
          <p className="mt-0.5 max-w-2xl text-[11.5px] leading-relaxed text-ink/65 dark:text-fog/65">
            {copy.sub}
          </p>
        </div>
        {branches && branches.length > 0 && (
          <button
            type="button"
            onClick={suggestAll}
            className={`rounded-[8px] border border-ink/10 px-3 py-1.5 text-[11.5px] font-semibold text-ink/60 transition hover:bg-ink/[0.04] dark:border-fog/10 dark:text-fog/60 dark:hover:bg-fog/[0.05] ${FOCUS}`}
          >
            {copy.suggest}
          </button>
        )}
      </div>

      {lockedFeature ? (
        <PlanRequiredCard feature={lockedFeature} compact className="mt-3" />
      ) : error && (
        <div role="alert" className="mt-3 flex flex-wrap items-center gap-2 rounded-[8px] bg-red-50 px-3 py-2 text-[12px] font-semibold text-red-700 ring-1 ring-red-200">
          <span className="min-w-0 flex-1">{error}</span>
          <button type="button" onClick={() => void load()} className={`underline underline-offset-2 ${FOCUS}`}>
            {copy.retry}
          </button>
        </div>
      )}
      {connected === false && (
        <p className="mt-4 rounded-[8px] bg-ink/[0.03] px-3 py-4 text-center text-[12px] text-ink/65 dark:bg-fog/[0.05] dark:text-fog/65">
          {copy.notConnected}
        </p>
      )}

      {connected && branches !== null && (
        <>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={copy.search}
              aria-label={copy.search}
              className="h-9 w-full max-w-xs rounded-[8px] border border-ink/10 bg-white px-3 text-[12.5px] text-ink outline-none focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-ink/20 dark:border-fog/10 dark:bg-ink dark:text-fog"
            />
            <span className="text-[11px] text-ink/65 dark:text-fog/65">
              {copy.channels.replace("{n}", String(channels.length))} · {copy.filterHint}
            </span>
          </div>
          {suggestNote && (
            <p className="mt-2 text-[11px] font-semibold text-deep-violet">
              {suggestNote} {copy.suggestionNote}
            </p>
          )}

          {branches.length === 0 ? (
            <p className="mt-4 rounded-[8px] bg-ink/[0.03] px-3 py-4 text-center text-[12px] text-ink/65 dark:bg-fog/[0.05] dark:text-fog/65">
              {copy.empty}
            </p>
          ) : visible.length === 0 ? (
            <p className="mt-4 rounded-[8px] bg-ink/[0.03] px-3 py-4 text-center text-[12px] text-ink/65 dark:bg-fog/[0.05] dark:text-fog/65">
              {copy.noMatch}
            </p>
          ) : (
            <ul className="mt-3 divide-y divide-ink/[0.06] dark:divide-fog/[0.08]">
              {visible.map((branch) => {
                const mapped = !!branch.channel_id;
                const isSuggested = suggested.has(branch.id) && !branch.channel_id;
                return (
                  <li key={branch.id} className="flex flex-wrap items-center gap-2 py-3">
                    <div className="min-w-[10rem] flex-1">
                      <p className="truncate text-[12.5px] font-semibold text-ink dark:text-fog">
                        {branch.name || branch.id}
                      </p>
                      <p className="truncate text-[11px] text-ink/65 dark:text-fog/65">
                        {branch.reference ? copy.reference.replace("{ref}", branch.reference) : ""}
                        {branch.phone ? ` · ${branch.phone}` : ""}
                      </p>
                    </div>
                    <span
                      className={`shrink-0 rounded-full px-2 py-0.5 text-[9.5px] font-bold uppercase tracking-wide ${
                        mapped
                          ? "bg-emerald-500/10 text-emerald-600"
                          : isSuggested
                            ? "bg-deep-violet/10 text-deep-violet"
                            : "bg-ink/[0.05] text-ink/65 dark:bg-fog/[0.06] dark:text-fog/65"
                      }`}
                    >
                      {mapped ? copy.mapped : isSuggested ? copy.suggested : copy.unmapped}
                    </span>
                    <select
                      value={drafts[branch.id] ?? ""}
                      onChange={(e) =>
                        setDrafts((prev) => ({ ...prev, [branch.id]: e.target.value }))
                      }
                      aria-label={`${branch.name} location`}
                      className="h-9 w-full rounded-[8px] border border-ink/10 bg-white px-2 text-[12px] text-ink outline-none dark:border-fog/10 dark:bg-ink dark:text-fog sm:w-56"
                    >
                      <option value="">{copy.notMapped}</option>
                      {channels.map((channel) => (
                        <option key={channel.id} value={channel.id}>
                          {channel.display_name || channel.id.slice(0, 8)}
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      onClick={() => void save(branch)}
                      disabled={!isDirty(branch) || saving === branch.id}
                      className="h-9 shrink-0 rounded-[8px] bg-deep-violet px-3 text-[11.5px] font-semibold text-white transition hover:bg-deep-violet/90 disabled:opacity-35"
                    >
                      {saving === branch.id
                        ? copy.saving
                        : saved === branch.id && !isDirty(branch)
                          ? copy.saved
                          : copy.save}
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </>
      )}

      {connected === null && !error && (
        <div className="mt-4 space-y-2" aria-hidden>
          {[0, 1, 2].map((i) => (
            <div key={i} className="h-12 animate-pulse rounded-[8px] bg-[var(--ui-sunken)]" />
          ))}
        </div>
      )}
    </section>
  );
}
