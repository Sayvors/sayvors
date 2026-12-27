"use client";

import { Suspense, useCallback, useEffect, useMemo, useState } from "react";
import Image from "next/image";
import { useSearchParams, useRouter } from "next/navigation";
import Link from "next/link";
import { fetchMetaAssets, type MetaAsset } from "@/lib/api-meta";
import { useI18n } from "@/lib/i18n/I18nProvider";
import ProfileForm from "./ProfileForm";
import NumbersHealth from "./NumbersHealth";
import WhatsAppSettings from "./WhatsAppSettings";
import CatalogPanel from "./CatalogPanel";
import TemplatesPanel from "./TemplatesPanel";

type Tab = "profile" | "numbers" | "settings" | "catalog" | "templates";

/* Official WhatsApp palette — light AND dark. The hub follows the app's .dark
 * class (ThemeProvider toggles it on <html>): light keeps the classic WhatsApp
 * Web look; dark uses WhatsApp's real dark-theme colors so the hub never sits
 * as a bright white panel inside the dark app shell. Components read these
 * tokens via Tailwind arbitrary values, e.g. bg-[var(--wa-panel)]. */
const WA_CSS = `
.wa-skin{
  --wa-bg:#eae6df; --wa-panel:#ffffff; --wa-panel-2:#f0f2f5; --wa-hover:#f5f6f6;
  --wa-text:#111b21; --wa-text-2:#5a6670; --wa-text-3:#5f6c75; --wa-label:#3b4a54;
  --wa-border:rgba(11,20,26,0.10); --wa-border-soft:rgba(11,20,26,0.06);
  --wa-header-bg:#008069; --wa-header-text:#ffffff; --wa-header-muted:rgba(255,255,255,0.8);
  --wa-deep:#075e54; --wa-on-deep:#ffffff; --wa-on-deep-muted:rgba(255,255,255,0.8);
  --wa-accent:#00a884; --wa-accent-deep:#008069;
  --wa-input-bg:#ffffff; --wa-input-border:#d1d7db;
  --wa-bubble-in:#ffffff; --wa-bubble-out:#d9fdd3;
  --wa-frame:#0b141a; --wa-track:rgba(11,20,26,0.08);
  --wa-warn-bg:#fcf5e8; --wa-warn-text:#855800;
  --wa-ok-bg:#e8f4ee; --wa-ok-text:#0b6b47;
  --wa-danger:#b42318;
}
.dark .wa-skin{
  --wa-bg:#0b141a; --wa-panel:#111b21; --wa-panel-2:#202c33; --wa-hover:#202c33;
  --wa-text:#e9edef; --wa-text-2:#8696a0; --wa-text-3:#8696a0; --wa-label:#d1d7db;
  --wa-border:rgba(233,237,239,0.10); --wa-border-soft:rgba(233,237,239,0.06);
  --wa-header-bg:#202c33; --wa-header-text:#e9edef; --wa-header-muted:#8696a0;
  --wa-deep:#202c33; --wa-on-deep:#e9edef; --wa-on-deep-muted:#8696a0;
  --wa-accent:#00a884; --wa-accent-deep:#00a884;
  --wa-input-bg:#2a3942; --wa-input-border:rgba(233,237,239,0.10);
  --wa-bubble-in:#202c33; --wa-bubble-out:#005c4b;
  --wa-frame:#111b21; --wa-track:rgba(233,237,239,0.12);
  --wa-warn-bg:#2a1c00; --wa-warn-text:#e4b96a;
  --wa-ok-bg:#043525; --wa-ok-text:#6fb99a;
  --wa-danger:#e7857a;
}
.wa-font{font-family:var(--font-inter),var(--font-arabic),"Segoe UI",Helvetica Neue,Helvetica,"Lucida Grande",Arial,sans-serif}
.wa-chat-canvas{background-color:#efeae2;background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='120' height='120' viewBox='0 0 120 120'%3E%3Cg fill='none' stroke='%23000' stroke-opacity='0.055' stroke-width='1.4'%3E%3Ccircle cx='18' cy='22' r='6'/%3E%3Cpath d='M45 12h14M52 5v14'/%3E%3Crect x='78' y='10' width='12' height='12' rx='2'/%3E%3Cpath d='M10 58q6-8 12 0t12 0'/%3E%3Ccircle cx='52' cy='62' r='3'/%3E%3Cpath d='M78 56l4 8 8 4-8 4-4 8-4-8-8-4 8-4z'/%3E%3Crect x='100' y='52' width='10' height='14' rx='5'/%3E%3Cpath d='M14 92l10-10M24 92L14 82'/%3E%3Ccircle cx='60' cy='100' r='7'/%3E%3Cpath d='M92 92h12M98 86v12'/%3E%3C/g%3E%3C/svg%3E")}
.dark .wa-chat-canvas{background-color:#0b141a;background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='120' height='120' viewBox='0 0 120 120'%3E%3Cg fill='none' stroke='%23ffffff' stroke-opacity='0.04' stroke-width='1.4'%3E%3Ccircle cx='18' cy='22' r='6'/%3E%3Cpath d='M45 12h14M52 5v14'/%3E%3Crect x='78' y='10' width='12' height='12' rx='2'/%3E%3Cpath d='M10 58q6-8 12 0t12 0'/%3E%3Ccircle cx='52' cy='62' r='3'/%3E%3Cpath d='M78 56l4 8 8 4-8 4-4 8-4-8-8-4 8-4z'/%3E%3Crect x='100' y='52' width='10' height='14' rx='5'/%3E%3Cpath d='M14 92l10-10M24 92L14 82'/%3E%3Ccircle cx='60' cy='100' r='7'/%3E%3Cpath d='M92 92h12M98 86v12'/%3E%3C/g%3E%3C/svg%3E")}
.wa-scroll::-webkit-scrollbar{width:6px}
.wa-scroll::-webkit-scrollbar-thumb{background:rgba(128,128,128,.35)}
`;

function initialsOf(n: MetaAsset): string {
  const base = (n.name || n.phone || "?").trim();
  const parts = base.split(/\s+/);
  if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase();
  return base.slice(0, 2).toUpperCase();
}

const WHATSAPP_TABS: Tab[] = ["profile", "numbers", "settings", "catalog", "templates"];

function fill(s: string, vars: Record<string, string | number>): string {
  return Object.entries(vars).reduce(
    (out, [k, v]) => out.replaceAll(`{${k}}`, String(v)),
    s,
  );
}

export default function WhatsAppHub() {
  const { t } = useI18n();
  const w = t.dashboard.whatsapp;
  const hubStatus = (status: string | null | undefined): string => {
    const key = String(status || "connected").toLowerCase();
    if (key === "connected") return w.hub.statusConnected;
    if (key === "disconnected") return w.hub.statusDisconnected;
    if (key === "pending") return w.hub.statusPending;
    if (key === "unknown") return w.hub.statusUnknown;
    return status || w.hub.statusUnknown;
  };
  const TAB_LABEL: Record<Tab, string> = {
    profile: w.tabs.profile,
    numbers: w.tabs.numbers,
    settings: w.tabs.settings,
    catalog: w.tabs.catalog,
    templates: w.tabs.templates,
  };
  const params = useSearchParams();
  const router = useRouter();
  const rawTab = params.get("tab");
  const tab: Tab = WHATSAPP_TABS.includes(rawTab as Tab)
    ? (rawTab as Tab)
    : "profile";
  const locParam = params.get("location") ?? "";
  const [numbers, setNumbers] = useState<MetaAsset[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [query, setQuery] = useState("");

  // Reloadable so child actions (register a number, re-validate) can refresh
  // the list without a full page reload.
  const loadNumbers = useCallback(async () => {
    try {
      const r = await fetchMetaAssets("whatsapp");
      setNumbers((r.assets ?? []).filter((a) => a.asset_type === "phone_number"));
      setLoadError(null);
    } catch (e) {
      setLoadError(e instanceof Error ? e.message : w.hub.loadFail);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    let dead = false;
    (async () => {
      try {
        const r = await fetchMetaAssets("whatsapp");
        if (dead) return;
        setNumbers((r.assets ?? []).filter((a) => a.asset_type === "phone_number"));
        setLoadError(null);
      } catch (e) {
        if (dead) return;
        setLoadError(e instanceof Error ? e.message : w.hub.loadFail);
      } finally {
        if (!dead) setLoading(false);
      }
    })();
    return () => {
      dead = true;
    };
  }, []);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return numbers;
    return numbers.filter((n) => `${n.name ?? ""} ${n.phone ?? ""}`.toLowerCase().includes(q));
  }, [numbers, query]);

  const activeId = useMemo(
    () => locParam || numbers.find((n) => n.active)?.external_asset_id || numbers[0]?.external_asset_id || "",
    [locParam, numbers]
  );
  const active = numbers.find((n) => n.external_asset_id === activeId) ?? numbers[0] ?? null;
  const needsFix = numbers.filter((n) => !n.active).length;

  const goto = (t: Tab, loc?: string) => {
    const q = new URLSearchParams();
    q.set("tab", t);
    const l = loc ?? activeId;
    if (l) q.set("location", l);
    router.replace(`?${q.toString()}`);
  };

  return (
    <div className="wa-skin wa-font flex h-full overflow-hidden bg-[var(--wa-bg)] text-[var(--wa-text)]">
      <style>{WA_CSS}</style>

      {/* ── Left: business number manager (tablet/desktop only) ── */}
      <aside className="hidden w-[300px] shrink-0 flex-col border-r border-[var(--wa-border)] bg-[var(--wa-panel)] md:flex xl:w-[340px]">
        <div className="flex items-center gap-3 bg-[var(--wa-header-bg)] px-4 py-3.5 text-[var(--wa-header-text)]">
          <Image src="/channels/whatsapp-logo.png" alt="WhatsApp" width={36} height={36} className="h-9 w-auto object-contain" />
          <div className="min-w-0 flex-1">
            <p className="truncate text-[16px] font-semibold leading-tight">{w.hub.businessNumbers}</p>
            <p className="text-[12px] text-[var(--wa-header-muted)]">
              {loading ? w.hub.loading : numbers.length === 0 ? w.hub.notConnected : needsFix > 0 ? fill(w.hub.attention, { count: needsFix }) : w.hub.allConnected}
            </p>
          </div>
        </div>
        <div className="bg-[var(--wa-panel-2)] px-3 py-2">
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={w.hub.searchPh}
            aria-label={w.hub.searchAria}
            className="min-h-9 w-full rounded-lg bg-[var(--wa-input-bg)] px-4 text-[13px] text-[var(--wa-text)] outline-none placeholder:text-[var(--wa-text-2)] focus:ring-2 focus:ring-[var(--wa-accent)]/40"
          />
        </div>
        <div className="wa-scroll min-h-0 flex-1 overflow-y-auto">
          {loading && (
            <div className="space-y-1 p-2">
              {[0, 1, 2].map((i) => (
                <div key={i} className="flex animate-pulse items-center gap-3 px-2 py-2.5">
                  <div className="h-[49px] w-[49px] rounded-[8px] bg-[var(--wa-track)]" />
                  <div className="flex-1"><div className="h-3.5 w-2/3 rounded bg-[var(--wa-track)]" /><div className="mt-1.5 h-3 w-1/2 rounded bg-[var(--wa-track)]" /></div>
                </div>
              ))}
            </div>
          )}
          {!loading && filtered.map((n) => {
            const isActive = n.external_asset_id === activeId;
            return (
              <button
                key={n.external_asset_id}
                onClick={() => goto(tab, n.external_asset_id)}
                aria-current={isActive}
                className={`flex w-full items-center gap-3 px-3 py-2.5 text-left transition ${isActive ? "bg-[var(--wa-panel-2)]" : "hover:bg-[var(--wa-hover)]"}`}
              >
                <span className="flex h-[49px] w-[49px] shrink-0 items-center justify-center rounded-[8px] bg-[var(--wa-accent)]/15 text-[var(--wa-accent-deep)]">
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" className="h-6 w-6"><path d="M3 21h18M5 21V7l7-4 7 4v14M9 21v-6h6v6" strokeLinecap="round" strokeLinejoin="round"/></svg>
                </span>
                <span className="min-w-0 flex-1 border-b border-[var(--wa-border-soft)] pb-2.5">
                  <span className="flex items-baseline justify-between gap-2">
                    <span className="truncate text-[16px] text-[var(--wa-text)]">{n.phone || n.name || w.hub.number}</span>
                    {!n.active && <span className="flex h-5 min-w-5 shrink-0 items-center justify-center rounded-full bg-[var(--wa-accent)] px-1.5 text-[11px] font-bold text-white">!</span>}
                  </span>
                  <span className="mt-0.5 flex items-center justify-between gap-2">
                    <span className="truncate text-[13px] text-[var(--wa-text-2)]">{n.name || w.hub.waNumber}</span>
                    <span className={`shrink-0 text-[11px] ${n.active ? "text-[var(--wa-text-2)]" : "font-semibold text-[var(--wa-accent)]"}`}>{n.active ? w.hub.live : w.hub.fix}</span>
                  </span>
                </span>
              </button>
            );
          })}
          {!loading && numbers.length === 0 && (
            <div className="p-6 text-center">
              <p className="text-[14px] font-semibold text-[var(--wa-text)]">{w.hub.empty}</p>
              <p className="mt-1 text-[13px] text-[var(--wa-text-2)]">{w.hub.emptyDesc}</p>
              <Link href="/dashboard/channels" className="mt-3 inline-block rounded-full bg-[var(--wa-accent)] px-5 py-2 text-[13px] font-semibold text-white">{w.hub.connect}</Link>
            </div>
          )}
        </div>
        <div className="border-t border-[var(--wa-border-soft)] px-4 py-2.5 text-[12px] text-[var(--wa-text-2)]">
          {numbers.length > 0 ? fill(w.hub.footerN, { count: numbers.length }) : w.hub.footerApi}
        </div>
      </aside>

      {/* ── Main: doodle chat area ── */}
      <main className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center gap-3 bg-[var(--wa-panel-2)] px-4 py-2.5">
          <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-[var(--wa-accent)]/15 text-[14px] font-semibold text-[var(--wa-accent-deep)]">
            {active ? initialsOf(active) : "WA"}
          </span>
          <div className="min-w-0 flex-1">
            <p className="truncate text-[15px] font-semibold text-[var(--wa-text)]">
              {active?.phone || active?.name || "WhatsApp"}
            </p>
            <p className="truncate text-[12px] text-[var(--wa-text-2)]">
              {loading
                ? w.hub.loading
                : active
                  ? active.active
                    ? fill(w.hub.online, { status: hubStatus(active.status) })
                    : w.hub.needsAttention
                  : w.hub.notConnected}
            </p>
          </div>
          {/* Mobile number picker — the sidebar list is hidden below md */}
          {numbers.length > 1 && (
            <select
              value={activeId}
              onChange={(e) => goto(tab, e.target.value)}
              aria-label={w.hub.switchAria}
              className="min-h-9 max-w-[140px] shrink-0 truncate rounded-lg bg-[var(--wa-panel)] px-2 text-[12px] font-semibold text-[var(--wa-accent-deep)] outline-none focus:ring-2 focus:ring-[var(--wa-accent)]/40 md:hidden"
            >
              {numbers.map((n) => (
                <option key={n.external_asset_id} value={n.external_asset_id}>
                  {(n.phone || n.name || n.external_asset_id).slice(0, 24)}
                </option>
              ))}
            </select>
          )}
        </header>
        <nav className="flex gap-1 overflow-x-auto bg-[var(--wa-panel)] px-4 shadow-[0_1px_2px_rgba(0,0,0,0.08)]" role="tablist" aria-label="WhatsApp sections">
          {WHATSAPP_TABS.map((t) => (
            <button
              key={t}
              role="tab"
              aria-selected={tab === t}
              onClick={() => goto(t)}
              className={`min-h-11 shrink-0 border-b-[3px] px-3.5 text-[13px] font-semibold uppercase tracking-wide transition ${tab === t ? "border-[var(--wa-accent)] text-[var(--wa-accent-deep)]" : "border-transparent text-[var(--wa-text-2)] hover:text-[var(--wa-text)]"}`}
            >
              {TAB_LABEL[t]}
            </button>
          ))}
        </nav>

        <div className="wa-chat-canvas wa-scroll min-h-0 flex-1 overflow-y-auto p-4 sm:p-6">
          <div className="w-full">
            {loadError && (
              <div role="alert" className="mx-auto mb-3 flex max-w-md items-center gap-2 rounded-lg bg-[var(--wa-warn-bg)] px-4 py-2.5 text-[13px] text-[var(--wa-warn-text)] shadow">
                <span className="flex-1">{loadError}</span>
                <button onClick={() => window.location.reload()} className="font-bold underline">{t.common.retry}</button>
              </div>
            )}
            {numbers.length === 0 && !loading && tab !== "catalog" && tab !== "templates" && (
              <div className="mx-auto max-w-md rounded-lg bg-[var(--wa-panel)] p-8 text-center shadow-[0_1px_2px_rgba(0,0,0,0.15)]">
                <div className="mx-auto flex h-16 w-16 items-center justify-center rounded-full bg-[var(--wa-accent)]/10 text-3xl">💬</div>
                <p className="mt-3 text-[16px] font-semibold text-[var(--wa-text)]">{w.hub.connectFirst}</p>
                <p className="mt-1 text-[13px] text-[var(--wa-text-2)]">{w.hub.connectFirstDesc}</p>
                <Link href="/dashboard/channels" className="mt-4 inline-block rounded-full bg-[var(--wa-accent)] px-6 py-2.5 text-[13px] font-semibold text-white">{w.hub.goChannels}</Link>
              </div>
            )}
            {/* key= remounts the form per number, so its loading state resets cleanly */}
            {active && tab === "profile" && <ProfileForm key={active.external_asset_id} phoneId={active.external_asset_id} businessName={active.name} />}
            {active && tab === "numbers" && (
              <NumbersHealth numbers={numbers} activeId={active.external_asset_id} onRefresh={loadNumbers} />
            )}
            {active && tab === "settings" && (
              <WhatsAppSettings
                phoneId={active.external_asset_id}
                phone={active.phone}
                businessName={active.name}
              />
            )}
            {/* Catalog and Templates are tenant-level, not per number: they
                render even before a number is connected. */}
            {tab === "catalog" && <CatalogPanel />}
            {tab === "templates" && <TemplatesPanel />}
          </div>
        </div>
      </main>
    </div>
  );
}

export function WhatsAppHubSuspense() {
  return (
    <Suspense>
      <WhatsAppHub />
    </Suspense>
  );
}
