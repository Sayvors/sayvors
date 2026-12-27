"use client";

import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { queryKeys } from "@/lib/query-keys";
import { apiFetch } from "@/lib/api-rag";
import { useI18n } from "@/lib/i18n/I18nProvider";
import LogoLoader from "@/components/LogoLoader";
import LocationMultiSelect, { type MultiSelectCopy } from "@/components/LocationMultiSelect";

import {
  ALL_BRANCHES,
  groupLiveCount,
  groupTargets,
  groupValue,
  parseGroupValue,
  useLocationGroups,
  type LocationGroup,
} from "@/lib/location-groups";

type Channel = { id: string; display_name: string | null; listing_id?: string | null };
type Service = { id: string; channel_id: string; name: string; category: string; description: string | null; is_offered: boolean; source: string; declared?: boolean; google_pushed?: boolean | null; google_error?: string | null };

type ServicesCopy = ReturnType<typeof useI18n>["t"]["dashboard"]["services"];

export default function ServicesPage({ embedded = false, listingId, scopeId, googleCurrent, bulkGoogleCurrent, onChanged }: { embedded?: boolean; listingId?: string; scopeId?: string; googleCurrent?: { name: string; offered?: boolean }[]; bulkGoogleCurrent?: { id: string; name: string; services: { name: string }[] }[]; onChanged?: () => void }) {
  const { t } = useI18n();
  const copy = t.dashboard.services;
  const queryClient = useQueryClient();
  const channelsQuery = useQuery({
    queryKey: queryKeys.services.channels(),
    queryFn: async () => {
      const data = await apiFetch("/api/v1/channels?limit=100");
      return (data.channels ?? []).filter(
        (channel: Channel & { platform: string }) => channel.platform === "google_reviews",
      ) as Channel[];
    },
    staleTime: 5 * 60 * 1000,
  });
  const channels = channelsQuery.data ?? [];
  const [selectedId, setSelectedId] = useState("");
  // Embedded on the Locations page: preselect that branch, or the scope the
  // Locations page is on (all branches, or one group), once channels load.
  useEffect(() => {
    if (scopeId) {
      setSelectedId(scopeId);
      return;
    }
    if (!listingId) return;
    const match = channels.find((c) => c.listing_id === listingId);
    if (match) setSelectedId(match.id);
  }, [listingId, scopeId, channels]);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  // Declaring a service publishes it to Google, so the choice is staged and
  // applied with one Save - the same pattern the rest of the Locations page
  // uses. Keyed by service id: true = declare, false = take off the profile.
  const [pending, setPending] = useState<Record<string, boolean>>({});
  const [savingPending, setSavingPending] = useState(false);
  const [name, setName] = useState("");
  // "Custom" is stored data (models.py default), and source "custom" is the
  // wire value the API filters on — both stay English regardless of locale.
  const [category, setCategory] = useState("Custom");
  const [description, setDescription] = useState("");
  // Bulk add: every checked branch gets the service (skip-dup by name).
  const [addLocIds, setAddLocIds] = useState<string[]>([]);

  const { groups } = useLocationGroups();
  // Groups key on the Google location id; this page keys on channel id.
  const listingMap: Record<string, string> = Object.fromEntries(
    channels.filter((c) => c.listing_id).map((c) => [c.listing_id as string, c.id]),
  );
  const selectedGroupId = parseGroupValue(selectedId);
  const selectedGroup = selectedGroupId ? groups.find((g) => g.id === selectedGroupId) ?? null : null;
  const groupChannelIds = groupTargets(selectedGroup, listingMap, channels.map((c) => c.id));

  const isAll = selectedId === ALL_BRANCHES || selectedGroup !== null;
  const scopeIds = selectedGroup ? groupChannelIds : channels.map((c) => c.id);
  const branchNames: Record<string, string> = Object.fromEntries(channels.map((c) => [c.id, c.display_name || copy.unnamedLocation]));
  const toggleLoc = (id: string) =>
    setAddLocIds((prev) => prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]);
  const selectAllLocs = () =>
    setAddLocIds((prev) => prev.length === scopeIds.length && scopeIds.length > 0 ? [] : scopeIds);
  // Group ticks add to the current selection so a group plus one extra
  // branch still works, matching the Posts picker.
  const selectGroupLocs = (channelIds: string[]) =>
    setAddLocIds((prev) => {
      const allOn = channelIds.every((id) => prev.includes(id));
      return allOn ? prev.filter((id) => !channelIds.includes(id)) : [...new Set([...prev, ...channelIds])];
    });
  // Groups for the picker need channel IDs, resolved through listing_id.
  const pickerGroups = groups
    .map((g) => ({ id: g.id, name: g.name, memberIds: groupTargets(g, listingMap, channels.map((c) => c.id)) }))
    .filter((g) => g.memberIds.length > 0);
  // Entering All-branches (or a group) view defaults to its members — the bulk case.
  const onScopeChange = (id: string) => {
    setSelectedId(id);
    const gid = parseGroupValue(id);
    const g = gid ? groups.find((x) => x.id === gid) ?? null : null;
    setAddLocIds(g ? groupTargets(g, listingMap, channels.map((c) => c.id)) : id === ALL_BRANCHES ? channels.map((c) => c.id) : [id].filter(Boolean));
  };

  useEffect(() => {
    if (channels.length > 0 && !selectedId) {
      setSelectedId(ALL_BRANCHES);
      setAddLocIds(channels.map((c) => c.id));
    }
  }, [channels, selectedId]);

  const groupChannelKey = groupChannelIds.join(",");

  const servicesQuery = useQuery({
    queryKey: queryKeys.services.list(selectedId, groupChannelKey),
    queryFn: async () => {
      const targets =
        selectedId === ALL_BRANCHES
          ? channels
          : selectedGroup
            ? channels.filter((c) => groupChannelIds.includes(c.id))
            : channels.filter((c) => c.id === selectedId);
      if (targets.length === 0) return [] as Service[];
      const lists = await Promise.all(targets.map(async (c) => {
        try { const data = await apiFetch(`/api/v1/channels/${c.id}/services`); return (data.services ?? []) as Service[]; }
        catch { return [] as Service[]; }
      }));
      return lists.flat();
    },
    enabled: channels.length > 0,
    staleTime: 30 * 1000,
  });
  const services = servicesQuery.data ?? [];
  const loading = channelsQuery.isPending || servicesQuery.isPending;

  async function addService() {
    const targets = (isAll ? addLocIds : [selectedId]).filter(Boolean);
    if (!name.trim() || targets.length === 0) return;
    setSaving(true); setMessage(null);
    const trimmed = name.trim().toLowerCase();
    let ok = 0;
    let skipped = 0;
    let failed = 0;
    let notPushed = 0;
    let firstErr = "";
    let googleErr = "";
    for (const chId of targets) {
      try {
        // Skip branches that already have this service (name, case-insensitive)
        // so re-saving never twins rows.
        let existing: Service[] = [];
        try {
          const data = await apiFetch(`/api/v1/channels/${chId}/services`);
          existing = (data.services ?? []) as Service[];
        } catch { /* treat as empty — add will decide */ }
        if (existing.some((s) => s.name.trim().toLowerCase() === trimmed)) {
          skipped += 1;
          continue;
        }
        const created = (await apiFetch(`/api/v1/channels/${chId}/services`, {
          method: "POST",
          body: JSON.stringify({ name: name.trim(), category: category.trim() || "Custom", description: description.trim() || null, source: "custom", is_offered: true }),
        })) as Service;
        ok += 1;
        // Google can refuse the whole service list. The row is saved either
        // way, so say what actually reached Google.
        if (created?.google_pushed === false) {
          notPushed += 1;
          if (!googleErr) googleErr = created?.google_error ?? "";
        }
      } catch (error) {
        failed += 1;
        if (!firstErr) firstErr = error instanceof Error ? error.message.slice(0, 140) : copy.errRequest;
      }
    }
    await queryClient.invalidateQueries({ queryKey: queryKeys.services.all() });
    setName("");
    setDescription("");
    const n = targets.length;
    if (n > 1) {
      const parts = [copy.detail.replace("{ok}", String(ok)).replace("{total}", String(n))];
      if (skipped) parts.push(copy.detailSkipped.replace("{count}", String(skipped)));
      if (notPushed) parts.push(copy.detailNotPushed.replace("{count}", String(notPushed)));
      if (failed) parts.push(copy.detailFailed.replace("{count}", String(failed)));
      setMessage(
        failed === 0 && skipped === 0 && notPushed === 0
          ? copy.savedAll.replace("{count}", String(n))
          : copy.savedPartial
              .replace("{detail}", parts.join(copy.listSeparator))
              .replace("{err}", firstErr ? ` — ${firstErr}` : "")
      );
    } else if (skipped) {
      setMessage(copy.alreadyThere);
    } else if (failed) {
      setMessage(`${copy.errSave} ${firstErr}`);
    } else if (notPushed) {
      setMessage(
        googleErr
          ? `${copy.googleRejected.replace("{err}", googleErr)} ${copy.notOnGoogle}`
          : copy.notOnGoogle,
      );
    } else {
      setMessage(copy.savedOne);
    }
    setSaving(false);
  }

  const servicesListKey = queryKeys.services.list(selectedId, groupChannelKey);

  const toggleServiceMutation = useMutation({
    mutationFn: async (service: Service) =>
      (await apiFetch(
        `/api/v1/channels/${service.channel_id}/services/${service.id}`,
        { method: "PUT", body: JSON.stringify({ is_offered: !service.is_offered }) },
      )) as Service,
    onSuccess: (updated) => {
      queryClient.setQueryData(servicesListKey, (old: Service[] | undefined) =>
        (old ?? []).map((item) => (item.id === updated.id ? updated : item)),
      );
    },
    onError: (error) =>
      setMessage(error instanceof Error ? error.message : copy.errUpdate),
  });

  const removeServiceMutation = useMutation({
    mutationFn: async (service: Service) => {
      await apiFetch(`/api/v1/channels/${service.channel_id}/services/${service.id}`, {
        method: "DELETE",
      });
      return service;
    },
    onSuccess: (service) => {
      queryClient.setQueryData(servicesListKey, (old: Service[] | undefined) =>
        (old ?? []).filter((item) => item.id !== service.id),
      );
    },
    onError: (error) =>
      setMessage(error instanceof Error ? error.message : copy.errDelete),
  });

  async function toggleService(service: Service) {
    const updated = await toggleServiceMutation.mutateAsync(service).catch(
      () => null,
    );
    if (updated?.google_pushed === false) {
      setMessage(
        updated?.google_error
          ? `${copy.googleRejected.replace("{err}", updated.google_error)} ${copy.notOnGoogle}`
          : copy.notOnGoogle,
      );
    }
  }

  async function removeService(service: Service) {
    await removeServiceMutation.mutateAsync(service).catch(() => null);
  }

  /** Stage a declaration change. Nothing is sent until Save. */
  const stageService = (service: Service, declared: boolean) =>
    setPending((prev) => ({ ...prev, [service.id]: declared }));

  /** Apply every staged change, one branch at a time. */
  const saveStaged = async () => {
    const ids = Object.keys(pending);
    if (ids.length === 0) return;
    setSavingPending(true);
    let failed = 0;
    let notPushed = 0;
    let firstErr = "";
    let googleErr = "";
    for (const id of ids) {
      const service = services.find((s) => s.id === id);
      if (!service) continue;
      const declared = pending[id];
      try {
        const updated = (await apiFetch(`/api/v1/channels/${service.channel_id}/services/${service.id}`, {
          method: "PUT",
          body: JSON.stringify(declared ? { declared: true, is_offered: true } : { declared: false }),
        })) as Service;
        queryClient.setQueryData(servicesListKey, (old: Service[] | undefined) =>
          (old ?? []).map((item) => (item.id === updated.id ? updated : item)),
        );
        if (updated?.google_pushed === false) {
          notPushed += 1;
          if (!googleErr) googleErr = updated?.google_error ?? "";
        }
      } catch (e) {
        failed += 1;
        if (!firstErr) firstErr = e instanceof Error ? e.message.slice(0, 140) : copy.errRequest;
      }
    }
    setPending({});
    setSavingPending(false);
    if (failed) setMessage(`${copy.errSave} ${firstErr}`);
    else if (notPushed) {
      setMessage(googleErr ? `${copy.googleRejected.replace("{err}", googleErr)} ${copy.notOnGoogle}` : copy.notOnGoogle);
    } else {
      setMessage(copy.savedOne);
    }
    // The live Google values moved - let the host page refresh them.
    onChanged?.();
  };

  return (
    <div className={embedded ? "space-y-4" : "h-full overflow-y-auto bg-[#f4f1ff] p-4 sm:p-6 dark:bg-[#14101f]"}>
      {embedded ? (
        <>
          {loading ? (
            <div className="flex justify-center py-12"><LogoLoader size={34} /></div>
          ) : (
            <>
              <StatsRow services={services} copy={copy} />
              {googleCurrent ? (
                <div className="rounded-[10px] border border-ink/[0.06] border-s-[3px] border-s-sky-400/70 bg-ink/[0.015] p-3 dark:border-fog/[0.06] dark:border-s-sky-400/50 dark:bg-fog/[0.03]">
                  <p className="font-sans text-[9px] font-semibold uppercase tracking-[0.16em] text-sky-700 dark:text-sky-300">
                    {copy.currentOnGoogle}
                  </p>
                  {googleCurrent.length === 0 ? (
                    <p className="mt-1.5 text-[12px] text-ink/60 dark:text-fog/60">{copy.googleHasNoServices}</p>
                  ) : (
                    <ul className="mt-1.5 space-y-0.5 text-[12px] text-ink/70 dark:text-fog/70">
                      {googleCurrent.map((item, i) => (
                        <li key={`${item.name}-${i}`}>{item.name}</li>
                      ))}
                    </ul>
                  )}
                </div>
              ) : null}
              {bulkGoogleCurrent ? (
                <div className="rounded-[10px] border border-ink/[0.06] border-s-[3px] border-s-sky-400/70 bg-ink/[0.015] p-3 dark:border-fog/[0.06] dark:border-s-sky-400/50 dark:bg-fog/[0.03]">
                  <p className="font-sans text-[9px] font-semibold uppercase tracking-[0.16em] text-sky-700 dark:text-sky-300">
                    {copy.currentOnGoogle}
                  </p>
                  <ul className="mt-1.5 space-y-1 text-[12px] text-ink/70 dark:text-fog/70">
                    {bulkGoogleCurrent.map((row) => (
                      <li key={row.id}>
                        <span className="font-semibold text-ink dark:text-fog">{row.name}</span>
                        <span className="text-ink/55 dark:text-fog/55">
                          {": "}
                          {row.services.length === 0
                            ? copy.googleHasNoServices
                            : row.services.map((s) => s.name).join(", ")}
                        </span>
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}
              <AddServiceForm
                name={name} category={category} description={description}
                onName={setName} onCategory={setCategory} onDescription={setDescription}
                isAll={isAll} channels={channels}
                selectedIds={isAll ? addLocIds : [selectedId].filter(Boolean)}
                onToggleLoc={toggleLoc} onSelectAll={selectAllLocs}
                onSelectGroup={selectGroupLocs} groups={pickerGroups} groupsLabel="Groups"
                saving={saving}
                canSave={!!name.trim() && (isAll ? addLocIds.length > 0 : !!selectedId)}
                onAdd={() => void addService()}
                copy={copy}
                multiSelectCopy={t.dashboard.multiSelect}
              />
              <ServiceGroup title={copy.yourServices} subtitle={copy.yourServicesSub} services={services.filter((service) => service.declared)} onToggle={toggleService} onDelete={removeService} onStage={stageService} pending={pending} branchNames={isAll ? branchNames : undefined} copy={copy} />
              <SuggestedServices services={services.filter((service) => !service.declared)} onStage={stageService} pending={pending} branchNames={isAll ? branchNames : undefined} copy={copy} />
              {Object.keys(pending).length > 0 ? (
                <div className="sticky bottom-0 z-10 flex flex-wrap items-center justify-between gap-3 rounded-[10px] border border-deep-violet/25 bg-[#F7F3FF] px-4 py-3 dark:bg-[#241a45]">
                  <p className="text-[12px] font-medium text-ink/75 dark:text-fog/75">
                    {copy.pendingServices.replace("{count}", String(Object.keys(pending).length))}
                  </p>
                  <button
                    onClick={() => void saveStaged()}
                    disabled={savingPending}
                    className="btn-primary justify-center disabled:opacity-50"
                  >
                    {savingPending ? copy.saving : copy.saveServices}
                  </button>
                </div>
              ) : null}
            </>
          )}
          {message && <div className="rounded-[8px] border border-deep-violet/15 bg-white px-4 py-3 text-[12px] text-ink/70 dark:border-violet-soft/20 dark:bg-[#1d1636] dark:text-fog/70">{message}</div>}
        </>
      ) : (
        <div className="mx-auto max-w-4xl space-y-5">
          <PageHeader connected={channels.length > 0} copy={copy} embedded={embedded} />
          {loading ? (
            <div className="flex justify-center rounded-[8px] border border-white bg-white py-24 dark:border-fog/[0.06] dark:bg-[#1d1636]"><LogoLoader size={34} /></div>
          ) : (
            <>
              <LocationPicker
                selectedId={selectedId}
                channels={channels}
                onChange={onScopeChange}
                copy={copy}
                groups={groups}
                listingMap={listingMap}
              />
              <StatsRow services={services} copy={copy} />
              {googleCurrent ? (
                <div className="rounded-[10px] border border-ink/[0.06] border-s-[3px] border-s-sky-400/70 bg-ink/[0.015] p-3 dark:border-fog/[0.06] dark:border-s-sky-400/50 dark:bg-fog/[0.03]">
                  <p className="font-sans text-[9px] font-semibold uppercase tracking-[0.16em] text-sky-700 dark:text-sky-300">
                    {copy.currentOnGoogle}
                  </p>
                  {googleCurrent.length === 0 ? (
                    <p className="mt-1.5 text-[12px] text-ink/60 dark:text-fog/60">{copy.googleHasNoServices}</p>
                  ) : (
                    <ul className="mt-1.5 space-y-0.5 text-[12px] text-ink/70 dark:text-fog/70">
                      {googleCurrent.map((item, i) => (
                        <li key={`${item.name}-${i}`}>{item.name}</li>
                      ))}
                    </ul>
                  )}
                </div>
              ) : null}
              {bulkGoogleCurrent ? (
                <div className="rounded-[10px] border border-ink/[0.06] border-s-[3px] border-s-sky-400/70 bg-ink/[0.015] p-3 dark:border-fog/[0.06] dark:border-s-sky-400/50 dark:bg-fog/[0.03]">
                  <p className="font-sans text-[9px] font-semibold uppercase tracking-[0.16em] text-sky-700 dark:text-sky-300">
                    {copy.currentOnGoogle}
                  </p>
                  <ul className="mt-1.5 space-y-1 text-[12px] text-ink/70 dark:text-fog/70">
                    {bulkGoogleCurrent.map((row) => (
                      <li key={row.id}>
                        <span className="font-semibold text-ink dark:text-fog">{row.name}</span>
                        <span className="text-ink/55 dark:text-fog/55">
                          {": "}
                          {row.services.length === 0
                            ? copy.googleHasNoServices
                            : row.services.map((s) => s.name).join(", ")}
                        </span>
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}
              <AddServiceForm
                name={name} category={category} description={description}
                onName={setName} onCategory={setCategory} onDescription={setDescription}
                isAll={isAll} channels={channels}
                selectedIds={isAll ? addLocIds : [selectedId].filter(Boolean)}
                onToggleLoc={toggleLoc} onSelectAll={selectAllLocs}
                onSelectGroup={selectGroupLocs} groups={pickerGroups} groupsLabel="Groups"
                saving={saving}
                canSave={!!name.trim() && (isAll ? addLocIds.length > 0 : !!selectedId)}
                onAdd={() => void addService()}
                copy={copy}
                multiSelectCopy={t.dashboard.multiSelect}
              />
              <ServiceGroup title={copy.yourServices} subtitle={copy.yourServicesSub} services={services.filter((service) => service.declared)} onToggle={toggleService} onDelete={removeService} onStage={stageService} pending={pending} branchNames={isAll ? branchNames : undefined} copy={copy} />
              <SuggestedServices services={services.filter((service) => !service.declared)} onStage={stageService} pending={pending} branchNames={isAll ? branchNames : undefined} copy={copy} />
              {Object.keys(pending).length > 0 ? (
                <div className="sticky bottom-0 z-10 flex flex-wrap items-center justify-between gap-3 rounded-[10px] border border-deep-violet/25 bg-[#F7F3FF] px-4 py-3 dark:bg-[#241a45]">
                  <p className="text-[12px] font-medium text-ink/75 dark:text-fog/75">
                    {copy.pendingServices.replace("{count}", String(Object.keys(pending).length))}
                  </p>
                  <button
                    onClick={() => void saveStaged()}
                    disabled={savingPending}
                    className="btn-primary justify-center disabled:opacity-50"
                  >
                    {savingPending ? copy.saving : copy.saveServices}
                  </button>
                </div>
              ) : null}
            </>
          )}
          {message && <div className="rounded-[8px] border border-deep-violet/15 bg-white px-4 py-3 text-[12px] text-ink/70 dark:border-violet-soft/20 dark:bg-[#1d1636] dark:text-fog/70">{message}</div>}
        </div>
      )}
    </div>
  );
}

function PageHeader({ connected, copy, embedded = false }: { connected: boolean; copy: ServicesCopy; embedded?: boolean }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div>
        {embedded ? (
          <h2 className="text-[16px] font-bold text-ink dark:text-fog">{copy.title}</h2>
        ) : (
          <h1 className="text-[22px] font-bold text-ink dark:text-fog">{copy.title}</h1>
        )}
        <p className="mt-1 text-[13px] text-ink/55 dark:text-fog/55">{copy.subtitle}</p>
      </div>
      <span className={`rounded-[8px] px-3 py-1.5 text-[11px] font-bold ${connected ? "bg-emerald-100 text-emerald-700 dark:bg-emerald-400/15 dark:text-emerald-300" : "bg-amber-100 text-amber-700 dark:bg-amber-400/15 dark:text-amber-300"}`}>
        {connected ? copy.googleConnected : copy.googleNotConnected}
      </span>
    </div>
  );
}

function LocationPicker({ selectedId, channels, onChange, copy, groups, listingMap }: {
  selectedId: string;
  channels: Channel[];
  onChange: (id: string) => void;
  copy: ServicesCopy;
  groups: LocationGroup[];
  listingMap: Record<string, string>;
}) {
  return (
    <div className="rounded-[12px] border border-ink/[0.07] bg-white p-5 dark:border-fog/[0.07] dark:bg-[#1d1636]">
      <label className="block text-[11px] font-bold text-ink/55 dark:text-fog/55">
        {copy.locationLabel}
        <select value={selectedId} onChange={(event) => onChange(event.target.value)} className="input-field mt-2">
          <option value="">{copy.noLocationData}</option>
          {channels.length > 0 && <option value={ALL_BRANCHES}>{copy.allBranches.replace("{count}", String(channels.length))}</option>}
          {groups
            .map((g) => ({ id: g.id, name: g.name, n: groupLiveCount(g, listingMap) }))
            .filter((g) => g.n > 0)
            .map((g) => (
              <option key={g.id} value={groupValue(g.id)}>
                {g.name} ({g.n})
              </option>
            ))}
          {channels.map((channel) => <option key={channel.id} value={channel.id}>{channel.display_name || copy.unnamedLocation}</option>)}
        </select>
      </label>
    </div>
  );
}

function StatsRow({ services, copy }: { services: Service[]; copy: ServicesCopy }) {
  const declared = services.filter((service) => service.declared);
  const stats = [
    { label: copy.statTotal, value: declared.length },
    { label: copy.statOffered, value: declared.filter((service) => service.is_offered).length },
    { label: copy.statCustom, value: declared.filter((service) => service.source === "custom").length },
  ];
  return (
    <div className="grid grid-cols-3 gap-px overflow-hidden rounded-[12px] border border-ink/[0.07] bg-ink/[0.06] dark:border-fog/[0.07] dark:bg-fog/[0.06]">
      {stats.map((stat) => (
        <Stat key={stat.label} label={stat.label} value={stat.value} />
      ))}
    </div>
  );
}

function AddServiceForm({ name, category, description, onName, onCategory, onDescription, isAll, channels, selectedIds, onToggleLoc, onSelectAll, onSelectGroup, groups, groupsLabel, saving, canSave, onAdd, copy, multiSelectCopy }: {
  name: string; category: string; description: string;
  onName: (v: string) => void; onCategory: (v: string) => void; onDescription: (v: string) => void;
  isAll: boolean; channels: Channel[];
  selectedIds: string[]; onToggleLoc: (id: string) => void; onSelectAll: () => void;
  onSelectGroup: (ids: string[]) => void; groups: { id: string; name: string; memberIds: string[] }[]; groupsLabel: string;
  saving: boolean; canSave: boolean;
  onAdd: () => void;
  copy: ServicesCopy;
  multiSelectCopy: MultiSelectCopy;
}) {
  return (
    <div className="rounded-[12px] border border-ink/[0.07] bg-white p-5 dark:border-fog/[0.07] dark:bg-[#1d1636]">
      <h2 className="text-[15px] font-bold text-ink dark:text-fog">{copy.addService}</h2>
      <p className="mt-1 text-[11px] text-ink/45 dark:text-fog/45">
        {isAll ? copy.addServiceAllHint : copy.addServiceSingleHint}
      </p>
      {isAll && channels.length > 0 && (
        <div className="mt-3">
          <p className="text-[11px] font-bold text-ink/55 dark:text-fog/55">{copy.addToBranches}</p>
          <span className="mt-2 block">
            <LocationMultiSelect
              locations={channels.map((c) => ({ id: c.id, name: c.display_name || copy.unnamedLocation }))}
              selectedIds={selectedIds}
              onToggle={onToggleLoc}
              onSelectAll={onSelectAll}
              onSelectGroup={onSelectGroup}
              groups={groups}
              groupsLabel={groupsLabel}
              copy={multiSelectCopy}
            />
          </span>
        </div>
      )}
      <div className="mt-4 grid gap-3 sm:grid-cols-3">
        <input value={name} onChange={(event) => onName(event.target.value)} placeholder={copy.namePlaceholder} className="input-field" />
        <input value={category} onChange={(event) => onCategory(event.target.value)} placeholder={copy.categoryPlaceholder} className="input-field" />
        <input value={description} onChange={(event) => onDescription(event.target.value)} placeholder={copy.descriptionPlaceholder} className="input-field" />
      </div>
      <p className="mt-2 text-[11px] text-ink/40 dark:text-fog/40">{copy.aiHint}</p>
      <button onClick={onAdd} disabled={saving || !canSave} className="mt-4 rounded-[8px] bg-deep-violet px-4 py-2.5 text-[12px] font-bold text-white disabled:opacity-40">
        {saving
          ? copy.saving
          : selectedIds.length > 1
            ? copy.addToBranchesBtn.replace("{count}", String(selectedIds.length))
            : copy.addService}
      </button>
    </div>
  );
}

function Stat({ label, value }: { label: string; value: number }) {
  return (
    <div className="bg-white px-4 py-3 dark:bg-[#1d1636]">
      <p className="font-sans text-[9px] font-semibold uppercase tracking-[0.16em] text-ink/40 dark:text-fog/40">{label}</p>
      <p className="mt-1.5 font-display text-[26px] font-semibold leading-none tracking-[-0.03em] tabular-nums text-ink dark:text-fog">{value}</p>
    </div>
  );
}

function ServiceGroup({ title, subtitle, services, onToggle, onDelete, onStage, pending, branchNames, copy }: { title: string; subtitle: string; services: Service[]; onToggle: (service: Service) => Promise<void>; onDelete: (service: Service) => Promise<void>; onStage: (service: Service, declared: boolean) => void; pending?: Record<string, boolean>; branchNames?: Record<string, string>; copy: ServicesCopy }) {
  const [filter, setFilter] = useState("");
  const q = filter.trim().toLowerCase();
  const visible = q
    ? services.filter((service) =>
        [service.name, service.category, service.description ?? "", branchNames?.[service.channel_id] ?? ""]
          .some((value) => value.toLowerCase().includes(q)),
      )
    : services;

  // Group by branch for display only when the rows span more than one branch.
  // The handlers stay per row, so grouping never merges two services into one.
  const byBranch = new Map<string, Service[]>();
  for (const service of visible) {
    const branch = branchNames?.[service.channel_id] ?? "";
    const rows = byBranch.get(branch) ?? [];
    rows.push(service);
    byBranch.set(branch, rows);
  }
  const showBranchHeads = !!branchNames && byBranch.size > 1;

  return (
    <section className="overflow-hidden rounded-[12px] border border-ink/[0.07] bg-white dark:border-fog/[0.07] dark:bg-[#1d1636]">
      <header className="flex flex-wrap items-center gap-2 border-b border-ink/[0.06] px-4 py-3 dark:border-fog/[0.06]">
        <div className="min-w-0 flex-1">
          <h2 className="text-[14px] font-bold tracking-tight text-ink dark:text-fog">{title}</h2>
          <p className="mt-0.5 text-[11px] text-ink/40 dark:text-fog/40">{subtitle}</p>
        </div>
        <div className="flex items-center gap-2">
          <input
            value={filter}
            onChange={(event) => setFilter(event.target.value)}
            placeholder={copy.filterPlaceholder}
            aria-label={copy.filterPlaceholder}
            className="input-field h-8 w-40 text-[11.5px]"
          />
          <span className="rounded-full bg-ink/[0.04] px-2.5 py-1 font-sans text-[10px] font-semibold text-ink/45 dark:bg-fog/[0.06] dark:text-fog/45">
            {visible.length}
          </span>
        </div>
      </header>
      {services.length === 0 ? (
        <div className="px-4 py-8 text-center text-[12px] text-ink/35 dark:text-fog/35">{copy.noServiceData}</div>
      ) : visible.length === 0 ? (
        <div className="px-4 py-8 text-center text-[12px] text-ink/35 dark:text-fog/35">{copy.noMatches}</div>
      ) : (
        <div>
          {[...byBranch.entries()].map(([branch, rows]) => (
            <div key={branch || "all"}>
              {showBranchHeads && (
                <div className="flex items-center gap-2 bg-ink/[0.02] px-4 py-1.5 dark:bg-fog/[0.03]">
                  <span className="font-sans text-[9px] font-semibold uppercase tracking-[0.14em] text-ink/40 dark:text-fog/40">
                    {branch || "—"}
                  </span>
                  <span className="font-sans text-[9px] text-ink/30 dark:text-fog/30">· {rows.length}</span>
                </div>
              )}
              <ul className="divide-y divide-ink/[0.05] dark:divide-fog/[0.05]">
                {rows.map((service) => (
                  <li
                    key={service.id}
                    className="flex items-center gap-3 px-4 py-2.5 transition hover:bg-ink/[0.015] dark:hover:bg-fog/[0.02]"
                  >
                    <button
                      onClick={() => void onToggle(service)}
                      aria-pressed={service.is_offered}
                      aria-label={copy.toggleOffered}
                      className={`flex h-5 w-5 shrink-0 items-center justify-center rounded-[6px] border-2 transition ${
                        service.is_offered
                          ? "border-deep-violet bg-deep-violet text-white dark:border-violet-soft dark:bg-violet-soft dark:text-ink"
                          : "border-ink/20 text-transparent hover:border-deep-violet/50 dark:border-fog/20 dark:hover:border-violet-soft/60"
                      }`}
                    >
                      <svg viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="2" className="h-2.5 w-2.5" aria-hidden>
                        <path d="M2 6l2.5 2.5L10 3" strokeLinecap="round" strokeLinejoin="round" />
                      </svg>
                    </button>
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="text-[12.5px] font-semibold text-ink dark:text-fog">{service.name}</span>
                        <span
                          className={`rounded-full px-1.5 py-0.5 text-[9px] font-bold uppercase tracking-[0.06em] ${
                            service.is_offered
                              ? "bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
                              : "bg-ink/[0.05] text-ink/40 dark:bg-fog/[0.06] dark:text-fog/40"
                          }`}
                        >
                          {service.is_offered ? copy.offered : copy.notOffered}
                        </span>
                      </div>
                      <p className="mt-0.5 truncate text-[11px] text-ink/40 dark:text-fog/40">
                        {[branchNames?.[service.channel_id], service.category, service.description].filter(Boolean).join(" · ")}
                      </p>
                    </div>
                    <button
                      onClick={() => onStage(service, false)}
                      className={`shrink-0 rounded-[6px] px-2 py-1 text-[10.5px] font-semibold transition hover:bg-ink/[0.04] dark:hover:bg-fog/[0.05] ${
                        pending?.[service.id] === false
                          ? "text-red-500"
                          : "text-ink/45 dark:text-fog/45"
                      }`}
                    >
                      {pending?.[service.id] === false ? copy.willBeRemoved : copy.removeFromProfile}
                    </button>
                    <button
                      onClick={() => void onDelete(service)}
                      aria-label={`${copy.delete}: ${service.name}`}
                      className="shrink-0 rounded-[6px] p-1.5 text-ink/30 transition hover:bg-red-50 hover:text-red-500 dark:text-fog/30 dark:hover:bg-red-500/10"
                    >
                      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" className="h-3.5 w-3.5" aria-hidden>
                        <path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13" strokeLinecap="round" strokeLinejoin="round" />
                      </svg>
                    </button>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

/** Google's category service types the merchant has not declared yet.
 *
 *  They are suggestions, not services the business offers: clicking one
 *  declares it, which publishes it to Google as a service item. */
function SuggestedServices({ services, onStage, pending, branchNames, copy }: { services: Service[]; onStage: (service: Service, declared: boolean) => void; pending?: Record<string, boolean>; branchNames?: Record<string, string>; copy: ServicesCopy }) {
  const [filter, setFilter] = useState("");
  const q = filter.trim().toLowerCase();
  const visible = q
    ? services.filter((service) =>
        [service.name, service.category, branchNames?.[service.channel_id] ?? ""]
          .some((value) => value.toLowerCase().includes(q)),
      )
    : services;

  return (
    <section className="overflow-hidden rounded-[12px] border border-ink/[0.07] bg-white dark:border-fog/[0.07] dark:bg-[#1d1636]">
      <header className="flex flex-wrap items-center gap-2 border-b border-ink/[0.06] px-4 py-3 dark:border-fog/[0.06]">
        <div className="min-w-0 flex-1">
          <h2 className="text-[14px] font-bold tracking-tight text-ink dark:text-fog">{copy.suggestedGroup}</h2>
          <p className="mt-0.5 text-[11px] text-ink/40 dark:text-fog/40">{copy.suggestedGroupSub}</p>
        </div>
        <div className="flex items-center gap-2">
          <input
            value={filter}
            onChange={(event) => setFilter(event.target.value)}
            placeholder={copy.filterPlaceholder}
            aria-label={copy.filterPlaceholder}
            className="input-field h-8 w-40 text-[11.5px]"
          />
          <span className="rounded-full bg-ink/[0.04] px-2.5 py-1 font-sans text-[10px] font-semibold text-ink/45 dark:bg-fog/[0.06] dark:text-fog/45">
            {visible.length}
          </span>
        </div>
      </header>
      {services.length === 0 ? (
        <div className="px-4 py-8 text-center text-[12px] text-ink/35 dark:text-fog/35">{copy.noSuggestions}</div>
      ) : visible.length === 0 ? (
        <div className="px-4 py-8 text-center text-[12px] text-ink/35 dark:text-fog/35">{copy.noMatches}</div>
      ) : (
        <div className="flex flex-wrap gap-1.5 p-4">
          {visible.map((service) => (
            <button
              key={service.id}
              onClick={() => onStage(service, true)}
              aria-pressed={pending?.[service.id] === true}
              className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-[11.5px] font-semibold transition focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-deep-violet/40 ${
                pending?.[service.id] === true
                  ? "border-deep-violet bg-deep-violet text-white dark:border-violet-soft dark:bg-violet-soft dark:text-ink"
                  : "border-ink/[0.12] bg-white text-ink/70 hover:border-deep-violet hover:text-deep-violet dark:border-fog/[0.12] dark:bg-[#1d1636] dark:text-fog/70 dark:hover:border-violet-soft dark:hover:text-violet-soft"
              }`}
            >
              <span aria-hidden className="font-sans text-[10px]">{pending?.[service.id] === true ? "✓" : "+"}</span>
              {service.name}
              {branchNames?.[service.channel_id] ? (
                <span className="font-normal opacity-70">· {branchNames[service.channel_id]}</span>
              ) : null}
            </button>
          ))}
        </div>
      )}
    </section>
  );
}
