"use client";

import { useCallback, useEffect, useState } from "react";
import {
  createPlan,
  fetchPlanFeatures,
  fetchPlans,
  updatePlan,
  type AdminPlan,
  type PlanCreateInput,
  type PlanFeatureSpec,
} from "@/lib/billing-api";

// Monthly X (Twitter) caps by meter key. Blank = code default; the ∞ toggle
// stores an explicit null (unlimited). Per-tenant overrides/bonuses live on
// each tenant's page and stack on top of these plan values.
const X_LIMIT_ACTIONS = [
  { key: "dm_create", label: "DMs sent / month", hint: "50 default" },
  { key: "post_create", label: "Posts / month", hint: "50 default" },
  { key: "post_create_with_url", label: "Posts with links / month", hint: "10 default · $0.20 each" },
  { key: "media_upload", label: "Media uploads / month", hint: "50 default" },
  { key: "post_delete", label: "Post deletes / month", hint: "50 default" },
  { key: "mention_read", label: "Mentions fetched / month", hint: "500 default" },
  { key: "dm_read", label: "DM poll reads / month", hint: "1000 default" },
  { key: "post_read", label: "Post reads / month (post-days)", hint: "3000 default" },
  { key: "user_read", label: "Profile reads / month", hint: "31 default (1/day)" },
] as const;

export default function PlansPage() {
  const [plans, setPlans] = useState<AdminPlan[]>([]);
  const [features, setFeatures] = useState<PlanFeatureSpec[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<AdminPlan | null>(null);
  const [creating, setCreating] = useState(false);

  // Form state
  const [slug, setSlug] = useState("");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [priceCents, setPriceCents] = useState(0);
  const [creditCents, setCreditCents] = useState(0);
  const [maxChannels, setMaxChannels] = useState<string>("");
  const [maxMessages, setMaxMessages] = useState<string>("");
  const [maxLocations, setMaxLocations] = useState<string>("");
  const [maxTeamMembers, setMaxTeamMembers] = useState<string>("");
  const [maxRegenerations, setMaxRegenerations] = useState<string>("");
  const [maxQuickResearch, setMaxQuickResearch] = useState<string>("");
  const [maxDeepResearch, setMaxDeepResearch] = useState<string>("");
  const [sortOrder, setSortOrder] = useState(0);
  const [isActive, setIsActive] = useState(true);
  const [isPublic, setIsPublic] = useState(true);
  const [featureFlags, setFeatureFlags] = useState<Record<string, boolean>>({});
  const [xLimitDraft, setXLimitDraft] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [p, f] = await Promise.all([fetchPlans(), fetchPlanFeatures()]);
      setPlans(p ?? []);
      setFeatures(f ?? []);
      if (!creating && !editing) {
        const defaults: Record<string, boolean> = {};
        (f ?? []).forEach((spec) => { defaults[spec.key] = spec.default; });
        setFeatureFlags(defaults);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load plans.");
    } finally {
      setLoading(false);
    }
  }, [creating, editing]);

  useEffect(() => { load(); }, [load]);

  const resetForm = () => {
    setSlug(""); setName(""); setDescription("");
    setPriceCents(0); setCreditCents(0);
    setMaxChannels(""); setMaxMessages(""); setMaxLocations(""); setMaxTeamMembers(""); setMaxRegenerations("");
    setMaxQuickResearch(""); setMaxDeepResearch("");
    setSortOrder(0); setIsActive(true); setIsPublic(true);
    setXLimitDraft({});
    const defaults: Record<string, boolean> = {};
    features.forEach((spec) => { defaults[spec.key] = spec.default; });
    setFeatureFlags(defaults);
  };

  const startEdit = (p: AdminPlan) => {
    setCreating(false);
    setEditing(p);
    setSlug(p.slug); setName(p.name); setDescription(p.description ?? "");
    setPriceCents(p.price_cents); setCreditCents(p.included_credit_cents);
    setMaxChannels(p.max_channels == null ? "" : String(p.max_channels));
    setMaxMessages(p.max_messages_per_month == null ? "" : String(p.max_messages_per_month));
    setMaxLocations(p.max_locations == null ? "" : String(p.max_locations));
    setMaxTeamMembers(p.max_team_members == null ? "" : String(p.max_team_members));
    setMaxRegenerations(p.max_regenerations_day == null ? "" : String(p.max_regenerations_day));
    setMaxQuickResearch(p.max_quick_research_month == null ? "" : String(p.max_quick_research_month));
    setMaxDeepResearch(p.max_deep_research_month == null ? "" : String(p.max_deep_research_month));
    setSortOrder(p.sort_order); setIsActive(p.is_active); setIsPublic(p.is_public ?? true);
    const xDraft: Record<string, string> = {};
    for (const a of X_LIMIT_ACTIONS) {
      if (p.x_limits && a.key in p.x_limits) {
        xDraft[a.key] = p.x_limits[a.key] === null ? "unlimited" : String(p.x_limits[a.key]);
      }
    }
    setXLimitDraft(xDraft);
    const flags: Record<string, boolean> = {};
    features.forEach((spec) => { flags[spec.key] = !!(p.features || {})[spec.key]; });
    setFeatureFlags(flags);
  };

  const startCreate = () => {
    setEditing(null);
    setCreating(true);
    resetForm();
  };

  const cancelForm = () => {
    setCreating(false);
    setEditing(null);
    resetForm();
  };

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    const xLimits: Record<string, number | null> = {};
    for (const a of X_LIMIT_ACTIONS) {
      const raw = (xLimitDraft[a.key] ?? "").trim().toLowerCase();
      if (raw === "") continue;
      if (raw === "unlimited") { xLimits[a.key] = null; continue; }
      const n = Number(raw);
      if (!Number.isFinite(n) || n < 0) {
        setError(`X limit for "${a.label}" must be a number, "unlimited", or blank.`);
        return;
      }
      xLimits[a.key] = Math.round(n);
    }
    setBusy(true);
    setError(null);
    try {
      const payload: PlanCreateInput = {
        slug: slug.trim(),
        name: name.trim(),
        description: description.trim() || null,
        price_cents: priceCents,
        included_credit_cents: creditCents,
        max_channels: maxChannels.trim() === "" ? null : Number(maxChannels),
        max_messages_per_month: maxMessages.trim() === "" ? null : Number(maxMessages),
        max_locations: maxLocations.trim() === "" ? null : Number(maxLocations),
        max_team_members: maxTeamMembers.trim() === "" ? null : Number(maxTeamMembers),
        max_regenerations_day: maxRegenerations.trim() === "" ? null : Number(maxRegenerations),
        max_quick_research_month: maxQuickResearch.trim() === "" ? null : Number(maxQuickResearch),
        max_deep_research_month: maxDeepResearch.trim() === "" ? null : Number(maxDeepResearch),
        x_limits: xLimits,
        features: featureFlags,
        is_active: isActive,
        is_public: isPublic,
        sort_order: sortOrder,
      };
      if (editing) {
        await updatePlan(editing.id, {
          name: payload.name,
          description: payload.description,
          price_cents: payload.price_cents,
          included_credit_cents: payload.included_credit_cents,
          max_channels: payload.max_channels,
          max_messages_per_month: payload.max_messages_per_month,
          max_locations: payload.max_locations,
          max_team_members: payload.max_team_members,
          max_regenerations_day: payload.max_regenerations_day,
          max_quick_research_month: payload.max_quick_research_month,
          max_deep_research_month: payload.max_deep_research_month,
          x_limits: payload.x_limits,
          features: payload.features,
          is_active: payload.is_active,
          is_public: payload.is_public,
          sort_order: payload.sort_order,
        });
      } else {
        await createPlan(payload);
      }
      cancelForm();
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Save failed.");
    } finally {
      setBusy(false);
    }
  };

  const toggleFeature = (key: string) => {
    setFeatureFlags((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  return (
    <div className="space-y-6">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-[20px] font-bold text-ink">Plans</h1>
          <p className="mt-0.5 text-[12px] text-ink/50">
            Define plans, pricing, limits, and which features each plan unlocks. Changes take effect for tenants on their next entitlement check.
          </p>
        </div>
        {!creating && !editing && (
          <button onClick={startCreate} className="btn-primary px-4 py-2 text-[12px] font-semibold">
            New plan
          </button>
        )}
      </div>

      {error && (
        <p role="alert" className="rounded-[2px] bg-red-50 px-3 py-2 text-[12px] font-medium text-red-700">{error}</p>
      )}

      {(creating || editing) && (
        <form onSubmit={submit} className="panel space-y-4 p-4">
          <p className="text-[12px] font-semibold text-ink">{editing ? `Edit ${editing.name}` : "New plan"}</p>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            {!editing && (
              <div>
                <label className="mb-1 block text-[11px] font-medium text-ink/60">Slug</label>
                <input className="input-field" value={slug} onChange={(e) => setSlug(e.target.value)} placeholder="starter" required />
              </div>
            )}
            <div>
              <label className="mb-1 block text-[11px] font-medium text-ink/60">Name</label>
              <input className="input-field" value={name} onChange={(e) => setName(e.target.value)} required />
            </div>
            <div className="sm:col-span-2">
              <label className="mb-1 block text-[11px] font-medium text-ink/60">Description</label>
              <input className="input-field" value={description} onChange={(e) => setDescription(e.target.value)} />
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-medium text-ink/60">Price (cents/mo)</label>
              <input className="input-field" type="number" min={0} value={priceCents} onChange={(e) => setPriceCents(Number(e.target.value))} />
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-medium text-ink/60">Included AI credit (cents)</label>
              <input className="input-field" type="number" min={0} value={creditCents} onChange={(e) => setCreditCents(Number(e.target.value))} />
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-medium text-ink/60">Max channels (blank = unlimited)</label>
              <input className="input-field" type="number" min={1} value={maxChannels} onChange={(e) => setMaxChannels(e.target.value)} />
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-medium text-ink/60">Max messages/month (blank = unlimited)</label>
              <input className="input-field" type="number" min={1} value={maxMessages} onChange={(e) => setMaxMessages(e.target.value)} />
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-medium text-ink/60">Max locations (blank = unlimited)</label>
              <input className="input-field" type="number" min={1} value={maxLocations} onChange={(e) => setMaxLocations(e.target.value)} />
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-medium text-ink/60">Max team members (blank = unlimited)</label>
              <input className="input-field" type="number" min={1} value={maxTeamMembers} onChange={(e) => setMaxTeamMembers(e.target.value)} />
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-medium text-ink/60">Max regenerations/day (blank = unlimited)</label>
              <input className="input-field" type="number" min={1} value={maxRegenerations} onChange={(e) => setMaxRegenerations(e.target.value)} />
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-medium text-ink/60">Quick research runs/month (blank = unlimited)</label>
              <input className="input-field" type="number" min={1} value={maxQuickResearch} onChange={(e) => setMaxQuickResearch(e.target.value)} />
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-medium text-ink/60">Deep research runs/month (blank = unlimited)</label>
              <input className="input-field" type="number" min={1} value={maxDeepResearch} onChange={(e) => setMaxDeepResearch(e.target.value)} />
            </div>
            <div>
              <label className="mb-1 block text-[11px] font-medium text-ink/60">Sort order</label>
              <input className="input-field" type="number" value={sortOrder} onChange={(e) => setSortOrder(Number(e.target.value))} />
            </div>
            <div className="flex items-center gap-2 pt-6">
              <input id="is_active" type="checkbox" checked={isActive} onChange={(e) => setIsActive(e.target.checked)} />
              <label htmlFor="is_active" className="text-[12px] text-ink">Active</label>
              <input id="is_public" type="checkbox" checked={isPublic} onChange={(e) => setIsPublic(e.target.checked)} />
              <label htmlFor="is_public" className="text-[12px] text-ink">Public catalog</label>
            </div>
          </div>

          <div>
            <p className="mb-2 text-[12px] font-semibold text-ink">Features</p>
            <p className="mb-3 text-[11px] text-ink/50">Check the features this plan unlocks. Unchecked features are denied to tenants on this plan.</p>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {features.map((spec) => (
                <label key={spec.key} className="flex items-start gap-2 rounded-[2px] border border-[var(--ui-line)] p-2 text-[12px]">
                  <input
                    type="checkbox"
                    checked={!!featureFlags[spec.key]}
                    onChange={() => toggleFeature(spec.key)}
                    className="mt-0.5"
                  />
                  <span>
                    <span className="font-medium text-ink">{spec.label}</span>
                    <span className="block text-[10px] text-ink/50">{spec.description}</span>
                  </span>
                </label>
              ))}
            </div>
          </div>

          <div>
            <p className="mb-2 text-[12px] font-semibold text-ink">X (Twitter) monthly limits</p>
            <p className="mb-3 text-[11px] text-ink/50">
              X bills Sayvors per action, so these caps bound what a tenant on this plan can spend on X each
              month. Blank = code default (shown per field). Tick ∞ for unlimited. Per-tenant overrides and
              bonus actions are edited on each tenant&apos;s page and stack on top of these values.
            </p>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {X_LIMIT_ACTIONS.map((a) => {
                const draft = xLimitDraft[a.key] ?? "";
                const unlimited = draft === "unlimited";
                return (
                  <div key={a.key} className="rounded-[2px] border border-[var(--ui-line)] p-2">
                    <label className="mb-1 block text-[11px] font-medium text-ink/70" htmlFor={`x-limit-${a.key}`}>
                      {a.label} <span className="text-ink/40">({a.hint})</span>
                    </label>
                    <div className="flex items-center gap-2">
                      <input
                        id={`x-limit-${a.key}`}
                        className="input-field disabled:opacity-40"
                        inputMode="numeric"
                        placeholder="default"
                        disabled={unlimited}
                        value={unlimited ? "" : draft}
                        onChange={(e) =>
                          setXLimitDraft((prev) => ({ ...prev, [a.key]: e.target.value }))
                        }
                      />
                      <label className="flex shrink-0 items-center gap-1 text-[12px] text-ink/70" title="Unlimited">
                        <input
                          type="checkbox"
                          checked={unlimited}
                          onChange={(e) =>
                            setXLimitDraft((prev) => ({
                              ...prev,
                              [a.key]: e.target.checked ? "unlimited" : "",
                            }))
                          }
                        />
                        ∞
                      </label>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          <div className="flex gap-2">
            <button type="submit" disabled={busy || !name.trim()} className="btn-primary px-4 py-2 text-[12px] font-semibold disabled:opacity-50">
              {busy ? "Saving…" : editing ? "Save changes" : "Create plan"}
            </button>
            <button type="button" onClick={cancelForm} className="btn-ghost px-4 py-2 text-[12px] font-semibold">
              Cancel
            </button>
          </div>
        </form>
      )}

      <div className="panel overflow-x-auto">
        <table className="w-full text-[12px]">
          <thead>
            <tr className="border-b border-[var(--ui-line)] text-left text-[11px] font-semibold uppercase tracking-wide text-ink/50">
              <th className="px-3 py-2">Name</th>
              <th className="px-3 py-2">Slug</th>
              <th className="px-3 py-2">Price</th>
              <th className="px-3 py-2">Credit</th>
              <th className="px-3 py-2">Channels</th>
              <th className="px-3 py-2">Msgs/mo</th>
              <th className="px-3 py-2">Locations</th>
              <th className="px-3 py-2">Team</th>
              <th className="px-3 py-2">Regen/day</th>
              <th className="px-3 py-2">X caps/mo</th>
              <th className="px-3 py-2">Features</th>
              <th className="px-3 py-2">Active</th>
              <th className="px-3 py-2">Public</th>
              <th className="px-3 py-2">Actions</th>
            </tr>
          </thead>
          <tbody>
            {loading ? (
              <tr><td colSpan={14} className="px-3 py-6 text-center text-ink/40">Loading…</td></tr>
            ) : plans.length === 0 ? (
              <tr><td colSpan={14} className="px-3 py-6 text-center text-ink/40">No plans yet.</td></tr>
            ) : (
              plans.map((p) => (
                <tr key={p.id} className="border-b border-[var(--ui-line)] last:border-0">
                  <td className="px-3 py-2 font-medium text-ink">{p.name}</td>
                  <td className="px-3 py-2 text-ink/60">{p.slug}</td>
                  <td className="px-3 py-2">{(p.price_cents / 100).toFixed(2)}</td>
                  <td className="px-3 py-2">{(p.included_credit_cents / 100).toFixed(2)}</td>
                  <td className="px-3 py-2">{p.max_channels ?? "∞"}</td>
                  <td className="px-3 py-2">{p.max_messages_per_month ?? "∞"}</td>
                  <td className="px-3 py-2">{p.max_locations ?? "∞"}</td>
                  <td className="px-3 py-2">{p.max_team_members ?? "∞"}</td>
                  <td className="px-3 py-2">{p.max_regenerations_day ?? "∞"}</td>
                  <td className="max-w-[220px] px-3 py-2 text-[10px] text-ink/60">
                    {p.x_limits && Object.keys(p.x_limits).length > 0
                      ? Object.entries(p.x_limits)
                          .map(([k, v]) => `${k.replace(/_/g, " ")}: ${v === null ? "∞" : v}`)
                          .join(", ")
                      : "code defaults"}
                  </td>
                  <td className="px-3 py-2 text-[10px] text-ink/60">
                    {Object.entries(p.features || {}).filter(([, v]) => v).map(([k]) => k).join(", ") || "—"}
                  </td>
                  <td className="px-3 py-2">{p.is_active ? "Yes" : "No"}</td>
                  <td className="px-3 py-2">{p.is_public ? "Yes" : "No"}</td>
                  <td className="px-3 py-2">
                    <button onClick={() => startEdit(p)} className="text-[11px] font-semibold text-deep-violet hover:underline">
                      Edit
                    </button>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
