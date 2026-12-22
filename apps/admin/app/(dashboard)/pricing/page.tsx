"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  fetchOfficialPrices,
  fetchPricing,
  savePricing,
  syncOfficialPricing,
  type OfficialPricesResponse,
  type PricingKind,
  type PricingRateRow,
} from "@/lib/pricing-api";

const FOCUS_RING =
  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-deep-violet";
const INPUT =
  "w-full rounded-[2px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-3 py-2 text-[12px] tabular-nums text-ink outline-none transition focus:border-deep-violet";

const VOICE_KINDS: PricingKind[] = [
  "asr_minute",
  "asr_minute_cost",
  "tts_kchar",
  "tts_kchar_cost",
];
const KIND_HELP: Record<PricingKind, string> = {
  llm_input: "Cost of 1M input (prompt) tokens. The tenant pays this × the margin multiplier.",
  llm_output: "Cost of 1M output (completion) tokens. The tenant pays this × the margin multiplier.",
  embed_input: "Cost of 1M embedding input tokens. Embeddings are charged × the margin multiplier on this rate, separate from chat tokens.",
  asr_minute: "Charged per started minute of audio. 0 = voice transcription is free.",
  asr_minute_cost: "Wholesale provider cost per audio minute, booked to finance actual cost. Independent of the retail ASR rate (never derived from it). Keyed by provider or provider:model.",
  tts_kchar: "Charged per 1,000 characters spoken. 0 = voice replies are free.",
  tts_kchar_cost: "Wholesale provider cost per 1,000 characters spoken, booked to finance actual cost. Independent of the retail TTS rate.",
  sc_per_usd: "Sayvors Credits per US dollar. 1,000 means 1 SC = $0.001.",
  margin_bp: "Target gross margin in basis points. 6,000 = 60% (2.5x cost).",
  infra_cost_micro_usd: "Attributable infrastructure cost added to every billable call, in micro-USD.",
};
const LLM_HELP =
  "Input and output rates in one row. Input = the prompt we send; output = the completion the model writes. 0 turns a meter off. A model-specific override (applied from the official table below) wins over its provider family.";

type LlmProvider = {
  key: string;
  label: string;
  input?: PricingRateRow;
  output?: PricingRateRow;
};

const usd = (cents: number) => `$${(cents / 100).toFixed(cents < 100 ? 4 : 2)}`;

/** Cents -> an editable dollar string ("150" -> "1.5", "0.15" -> "0.0015"). */
function dollarsInput(cents: number): string {
  const value = Number((cents / 100).toFixed(6));
  return Number.isFinite(value) ? String(value) : "0";
}

/** An editable dollar string -> cents, keeping fractional cents (0.0015 -> 0.15). */
function toCents(dollars: string): number {
  const value = Number(dollars);
  if (!Number.isFinite(value)) return 0;
  // Four decimals of a cent is finer than any provider's per-token price.
  return Math.round(value * 100 * 10_000) / 10_000;
}

function tokensPerDollar(cents: number): string {
  if (!Number.isFinite(cents) || cents <= 0) return "free";
  const tokens = (1_000_000 * 100) / cents;
  return tokens >= 1_000_000
    ? `${(tokens / 1_000_000).toFixed(2)}M`
    : `${Math.round(tokens / 1000)}k`;
}

function perDollar(cents: number): string {
  const tokens = tokensPerDollar(cents);
  return tokens === "free" ? "free" : `${tokens} / $1`;
}

/** Human translation of a rate: dollars per 1M tokens, tokens per dollar. */
function explain(kind: PricingKind, cents: number): string {
  if (cents <= 0) return "free — no wallet debit";
  if (kind === "llm_input" || kind === "llm_output" || kind === "embed_input") {
    const tokensPerDollar = (1_000_000 * 100) / cents;
    const perMillion = `$${(cents / 100).toFixed(cents % 1 === 0 ? 2 : 4)} per 1M`;
    return `${perMillion} · ≈ ${tokensPerDollar >= 1_000_000
      ? `${(tokensPerDollar / 1_000_000).toFixed(2)}M`
      : `${Math.round(tokensPerDollar / 1000)}k`} tokens per $1`;
  }
  if (kind === "asr_minute" || kind === "asr_minute_cost") {
    const suffix = kind === "asr_minute_cost" ? " provider" : "";
    return `$${(cents / 100).toFixed(2)} per minute${suffix} · ${usd(cents * 60)} per audio hour`;
  }
  if (kind === "tts_kchar_cost") {
    return `${usd(cents)} per 1k chars provider · ${usd(cents * 1000)} per 1M chars`;
  }
  return `${usd(cents)} per 1k chars · ${usd(cents * 1000)} per 1M chars`;
}

export default function AdminPricingPage() {
  const [rows, setRows] = useState<PricingRateRow[]>([]);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  // Only the provider we actually route through is shown by default; the
  // other rows stay in the table, just hidden behind this toggle.
  const [showAllProviders, setShowAllProviders] = useState(false);
  // Official OpenRouter prices: reference for judging a custom rate.
  const [official, setOfficial] = useState<OfficialPricesResponse | null>(null);
  const [officialBusy, setOfficialBusy] = useState(false);
  const [officialQuery, setOfficialQuery] = useState("");
  const [applyingOfficial, setApplyingOfficial] = useState<string | null>(null);
  const [syncingOfficial, setSyncingOfficial] = useState(false);

  const load = useCallback(() => {
    setLoading(true);
    setError(null);
    fetchPricing()
      .then((data) => {
        setRows(data);
        setDraft(
          Object.fromEntries(
            data.map((r) => [`${r.kind}:${r.key}`, String(r.unit_price_cents)]),
          ),
        );
      })
      .catch((e) => setError(e instanceof Error ? e.message : "Could not load rates."))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => { load(); }, [load]);

  const loadOfficial = useCallback((refresh = false) => {
    setOfficialBusy(true);
    fetchOfficialPrices(refresh)
      .then(setOfficial)
      .catch((e) =>
        setOfficial({
          source: "unavailable",
          fetched_at: null,
          models: [],
          error: e instanceof Error ? e.message : "Could not load official prices.",
        }),
      )
      .finally(() => setOfficialBusy(false));
  }, []);

  useEffect(() => { loadOfficial(); }, [loadOfficial]);

  const llmProviders = useMemo(() => {
    const byKey = new Map<string, LlmProvider>();
    for (const row of rows) {
      if (row.kind !== "llm_input" && row.kind !== "llm_output") continue;
      // Exact provider:model overrides live in their own section, not as
      // fake provider families in this table.
      if (row.key.includes(":")) continue;
      const provider = byKey.get(row.key) ?? { key: row.key, label: row.label };
      if (row.kind === "llm_input") provider.input = row;
      else provider.output = row;
      byKey.set(row.key, provider);
    }
    return [...byKey.values()].sort((a, b) => {
      // OpenRouter first so the visible-by-default row is at the top.
      if (a.key === "openrouter") return -1;
      if (b.key === "openrouter") return 1;
      return a.key.localeCompare(b.key);
    });
  }, [rows]);
  const openrouterOnly = llmProviders.filter((provider) => provider.key === "openrouter");
  // Never hide everything: if OpenRouter has no rows, fall back to the list.
  const visibleProviders =
    showAllProviders || openrouterOnly.length === 0 ? llmProviders : openrouterOnly;

  const voiceGroups = useMemo(
    () =>
      VOICE_KINDS.map((kind) => ({
        kind,
        label: rows.find((r) => r.kind === kind)?.label ?? kind,
        rows: rows.filter((r) => r.kind === kind),
      })),
    [rows],
  );

  const embedRows = useMemo(
    () =>
      rows
        .filter((r) => r.kind === "embed_input" && !r.key.includes(":"))
        .sort((a, b) => a.key.localeCompare(b.key)),
    [rows],
  );

  const modelOverrides = useMemo(
    () =>
      rows
        .filter(
          (r) =>
            (r.kind === "llm_input" ||
              r.kind === "llm_output" ||
              r.kind === "embed_input" ||
              r.kind === "asr_minute_cost" ||
              r.kind === "tts_kchar_cost") &&
            r.key.includes(":"),
        )
        .sort((a, b) =>
          `${a.key}:${a.kind}`.localeCompare(`${b.key}:${b.kind}`),
        ),
    [rows],
  );

  const creditRows = useMemo(
    () =>
      rows.filter((r) =>
        ["sc_per_usd", "margin_bp", "infra_cost_micro_usd"].includes(r.kind),
      ),
    [rows],
  );
  const scRate = Number(
    draft["sc_per_usd:rate"] ??
      rows.find((r) => r.kind === "sc_per_usd")?.unit_price_cents ??
      1000,
  );
  const marginBp = Number(
    draft["margin_bp:default"] ??
      rows.find((r) => r.kind === "margin_bp")?.unit_price_cents ??
      6000,
  );
  const multiplier = marginBp >= 10_000 ? 2.5 : 10_000 / (10_000 - marginBp);

  // What we charge for the OpenRouter family: the family rate times the
  // margin multiplier. Unsaved edits in the inputs are reflected so the
  // comparison updates while an admin experiments.
  const openrouterRate = (kind: "llm_input" | "llm_output") => {
    const row = rows.find((r) => r.kind === kind && r.key === "openrouter");
    if (!row) return 0;
    const value = Number(draft[`${kind}:openrouter`] ?? row.unit_price_cents);
    return Number.isFinite(value) ? value : 0;
  };
  const ourChargeIn = openrouterRate("llm_input") * multiplier;
  const ourChargeOut = openrouterRate("llm_output") * multiplier;

  /** Effective rate for one official OpenRouter model: exact override else family. */
  const modelRateCents = (
    modelId: string,
    kind: "llm_input" | "llm_output",
  ): number => {
    const key = `openrouter:${modelId}`;
    const override = rows.find((r) => r.kind === kind && r.key === key);
    if (!override) return openrouterRate(kind);
    const value = Number(draft[`${kind}:${key}`] ?? override.unit_price_cents);
    return Number.isFinite(value) ? value : 0;
  };

  const officialModels = useMemo(() => {
    const list = official?.models ?? [];
    const q = officialQuery.trim().toLowerCase();
    return q
      ? list.filter(
          (m) => m.id.toLowerCase().includes(q) || m.name.toLowerCase().includes(q),
        )
      : list;
  }, [official, officialQuery]);
  const OFFICIAL_SHOWN = 25;
  const applyOfficial = useCallback(
    async (model: { id: string; input_cents_per_million: number; output_cents_per_million: number }) => {
      const key = `openrouter:${model.id}`;
      if (key.length > 120) {
        setError("This model id is too long for an exact override key.");
        return;
      }
      setApplyingOfficial(model.id);
      setError(null);
      setNotice(null);
      try {
        const results = await Promise.allSettled([
          savePricing("llm_input", key, model.input_cents_per_million),
          savePricing("llm_output", key, model.output_cents_per_million),
        ]);
        const failed = results.find(
          (result): result is PromiseRejectedResult => result.status === "rejected",
        );
        if (failed) throw failed.reason;
        setNotice(
          `Model override saved for ${key} · $${(model.input_cents_per_million / 100).toFixed(4)} in / $${(model.output_cents_per_million / 100).toFixed(4)} out per 1M.`,
        );
        load();
      } catch (e) {
        setError(e instanceof Error ? e.message : "Could not save official rate.");
      } finally {
        setApplyingOfficial(null);
      }
    },
    [load],
  );
  const syncOfficial = useCallback(async () => {
    setSyncingOfficial(true);
    setError(null);
    setNotice(null);
    try {
      const result = await syncOfficialPricing(false);
      if (result.source !== "openrouter") {
        throw new Error(result.error || "Official price list is unavailable.");
      }
      const missing = (result.missing || []).length;
      setNotice(
        `Synced exact rates for ${result.updated} configured OpenRouter model(s)` +
          (missing ? ` · ${missing} missing from the official list` : ""),
      );
      load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Official pricing sync failed.");
    } finally {
      setSyncingOfficial(false);
    }
  }, [load]);
  // Worst of input/output: a model is only "healthy" if neither side sells
  // below what the provider charges.
  const priceVerdict = (
    officialIn: number,
    officialOut: number,
    chargeIn: number,
    chargeOut: number,
  ) => {
    const pairs = [
      [officialIn, chargeIn],
      [officialOut, chargeOut],
    ].filter(([cost]) => cost > 0);
    if (pairs.length === 0) return null;
    const margins = pairs.map(([cost, price]) => (price > 0 ? 1 - cost / price : -1));
    const worst = Math.min(...margins);
    if (worst < 0)
      return { label: "below cost", className: "bg-red-50 text-red-700 ring-1 ring-red-200" };
    if (worst < 0.4)
      return { label: `${Math.round(worst * 100)}% margin`, className: "bg-amber-50 text-amber-700 ring-1 ring-amber-200" };
    return { label: `${Math.round(worst * 100)}% margin`, className: "bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200" };
  };

  const save = useCallback(async (row: PricingRateRow) => {
    const raw = draft[`${row.kind}:${row.key}`];
    const value = Number(raw);
    if (!Number.isFinite(value) || value < 0) {
      setError("Enter a rate of 0 or more (cents per unit).");
      return;
    }
    setBusy(`${row.kind}:${row.key}`);
    setError(null);
    setNotice(null);
    try {
      await savePricing(row.kind, row.key, value);
      setNotice(`${row.label} · ${row.key} set to ${value} cents. Applies to the next call.`);
      load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Save failed.");
    } finally {
      setBusy(null);
    }
  }, [draft, load]);

  const saveLlm = useCallback(
    async (provider: LlmProvider) => {
      const inputId = provider.input ? `llm_input:${provider.key}` : null;
      const outputId = provider.output ? `llm_output:${provider.key}` : null;
      const inputValue = inputId ? Number(draft[inputId]) : null;
      const outputValue = outputId ? Number(draft[outputId]) : null;
      const invalid = (value: number | null) =>
        value !== null && (!Number.isFinite(value) || value < 0);
      if (invalid(inputValue) || invalid(outputValue)) {
        setError("Enter a rate of 0 or more (cents per 1M tokens).");
        return;
      }

      const id = `llm:${provider.key}`;
      setBusy(id);
      setError(null);
      setNotice(null);
      try {
        const calls: Promise<PricingRateRow>[] = [];
        if (provider.input && inputValue !== provider.input.unit_price_cents) {
          calls.push(savePricing("llm_input", provider.key, inputValue as number));
        }
        if (provider.output && outputValue !== provider.output.unit_price_cents) {
          calls.push(savePricing("llm_output", provider.key, outputValue as number));
        }
        if (calls.length === 0) {
          setNotice(`${provider.key}: no changes.`);
          return;
        }

        const results = await Promise.allSettled(calls);
        const failures = results.filter(
          (result): result is PromiseRejectedResult =>
            result.status === "rejected",
        );
        const summary = [
          provider.input ? `input ${inputValue}¢` : null,
          provider.output ? `output ${outputValue}¢` : null,
        ]
          .filter(Boolean)
          .join(" · ");

        load();
        if (failures.length) {
          setError(
            failures
              .map((failure) =>
                failure.reason instanceof Error
                  ? failure.reason.message
                  : String(failure.reason),
              )
              .join(" · "),
          );
        } else {
          setNotice(
            `${provider.key} · ${summary}. Applies to the next call.`,
          );
        }
      } catch (e) {
        load();
        setError(e instanceof Error ? e.message : "Save failed.");
      } finally {
        setBusy(null);
      }
    },
    [draft, load],
  );

  return (
    <div className="space-y-4">
      <div className="admin-rise flex flex-col gap-3 lg:flex-row lg:items-end lg:justify-between">
        <div className="min-w-0">
          <p className="text-[10px] font-bold uppercase tracking-[0.18em] text-ink/40">Sayvors · Admin</p>
          <h1 className="mt-1 text-[22px] font-bold tracking-tight text-ink">Pricing</h1>
          <p className="mt-1.5 max-w-[760px] text-[14px] font-medium leading-relaxed text-ink sm:text-[15px]">
            The billable rate card. Every LLM call and every billed voice minute is priced from
            here — the wallet is debited in <b className="font-bold text-deep-violet">US cents</b>.
            Change a number, save, and the next call uses it; no deploy or restart.
          </p>
        </div>
        <button
          onClick={load}
          className={`shrink-0 rounded-[2px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-3 py-1.5 text-[11px] font-semibold text-ink/60 transition hover:border-deep-violet hover:text-deep-violet ${FOCUS_RING}`}
        >
          Refresh
        </button>
      </div>

      <div className="rounded-[2px] border border-[var(--ui-line)] bg-[var(--ui-surface)] px-3.5 py-3 text-[12px] leading-relaxed text-ink/70">
        <b className="font-bold text-ink">How the math works:</b> one call costs
        <code className="mx-1 rounded bg-ink/[0.05] px-1">input tokens / 1M × input rate</code>
        +
        <code className="mx-1 rounded bg-ink/[0.05] px-1">output tokens / 1M × output rate</code>
        for its provider family, plus the per-call infra cost. The tenant is charged that
        <b className="font-bold"> × the margin multiplier</b> (from the target margin below),
        converted to Sayvors Credits at the SC rate, rounded up to the next cent. Voice is
        post-paid: minutes × the ASR rate, charged after the note is transcribed. A rate of
        <b className="font-bold">0</b> means that meter is off.
        <span className="mt-1 block text-ink/45">
          100 ¢ = $1.00. So 100 ¢/1M tokens = $1 per 1M tokens; the groq default of 15 ¢/1M =
          $0.15 per 1M, i.e. about 6.7M tokens per $1.
        </span>
      </div>

      {error ? (
        <div role="alert" className="rounded-[2px] border border-red-200 bg-red-50 px-3 py-2.5 text-[12px] text-red-700">{error}</div>
      ) : null}
      {notice ? (
        <div className="rounded-[2px] border border-emerald-200 bg-emerald-50 px-3 py-2.5 text-[12px] text-emerald-800">{notice}</div>
      ) : null}

      {loading ? (
        <div className="grid gap-3" aria-hidden aria-label="Loading rates">
          {[1, 2, 3].map((i) => <div key={i} className="h-40 animate-pulse rounded-[2px] bg-ink/[0.04]" />)}
        </div>
      ) : (
        <div className="grid gap-3">
          {/* Sayvors Credits formula: rate, margin, infrastructure cost. */}
          <section className="panel p-4 sm:p-5" aria-labelledby="kind-credits">
            <div className="flex flex-wrap items-end justify-between gap-2">
              <div>
                <h2 id="kind-credits" className="text-[13px] font-bold text-ink">
                  Sayvors Credits &amp; margin
                </h2>
                <p className="mt-1 text-[11px] leading-relaxed text-ink/50">
                  1 SC = $1 ÷ rate. Price = delivery cost ÷ (1 − margin). Credits charged =
                  price × rate. Every metered call stores the exact integers.
                </p>
              </div>
              <p className="text-[10px] font-medium text-ink/35">
                {scRate.toLocaleString()} SC / $1 · {(multiplier).toFixed(2)}× ·{" "}
                {(scRate * multiplier).toLocaleString(undefined, { maximumFractionDigits: 0 })} SC per $1 cost
              </p>
            </div>
            <div className="mt-3 grid gap-3 sm:grid-cols-3">
              {creditRows.map((row) => {
                const id = `${row.kind}:${row.key}`;
                const value = draft[id] ?? String(row.unit_price_cents);
                return (
                  <div key={id} className="rounded-[2px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-3">
                    <label htmlFor={`credit-${id}`} className="block text-[10px] font-bold uppercase tracking-[0.1em] text-ink/45">
                      {row.label}
                    </label>
                    <p className="mt-0.5 text-[10px] text-ink/35">{row.unit}</p>
                    <div className="mt-2 flex items-center gap-1.5">
                      <input
                        id={`credit-${id}`}
                        type="number"
                        min="0"
                        step={row.kind === "sc_per_usd" ? "1" : "0.01"}
                        value={value}
                        onChange={(e) => setDraft((prev) => ({ ...prev, [id]: e.target.value }))}
                        className="h-9 w-full rounded-[2px] border border-[var(--ui-line)] bg-white px-2.5 text-[12px] tabular-nums text-ink outline-none focus:border-deep-violet"
                      />
                      <button
                        onClick={() => void save(row)}
                        disabled={busy !== null}
                        className={`shrink-0 rounded-[2px] bg-deep-violet px-2.5 py-2 text-[11px] font-bold text-white transition hover:bg-deep-violet/90 disabled:opacity-50 ${FOCUS_RING}`}
                      >
                        {busy === id ? "…" : "Save"}
                      </button>
                    </div>
                    <p className="mt-1 text-[10px] text-ink/30">
                      default {row.default_cents}
                      {row.overridden ? " · overridden" : ""}
                    </p>
                  </div>
                );
              })}
            </div>
          </section>

          {/* LLM: one row per provider, both meters side by side. */}
          <section className="panel p-4 sm:p-5" aria-labelledby="kind-llm">
            <div className="flex flex-wrap items-end justify-between gap-2">
              <div>
                <h2 id="kind-llm" className="text-[13px] font-bold text-ink">
                  LLM token rates
                </h2>
                <p className="mt-1 text-[11px] leading-relaxed text-ink/50">
                  {LLM_HELP}
                </p>
              </div>
              <div className="text-right">
                <p className="text-[10px] font-medium text-ink/35">
                  Input + output · one save per provider
                </p>
                {llmProviders.length > visibleProviders.length && (
                  <button
                    type="button"
                    onClick={() => setShowAllProviders(true)}
                    className={`mt-1 text-[10px] font-bold text-deep-violet hover:underline ${FOCUS_RING}`}
                  >
                    Show all providers ({llmProviders.length})
                  </button>
                )}
                {showAllProviders && llmProviders.length > 1 && (
                  <button
                    type="button"
                    onClick={() => setShowAllProviders(false)}
                    className={`mt-1 text-[10px] font-bold text-deep-violet hover:underline ${FOCUS_RING}`}
                  >
                    Show OpenRouter only
                  </button>
                )}
              </div>
            </div>

            <div className="mt-3 overflow-hidden rounded-[2px] border border-[var(--ui-line)]">
              <div className="hidden grid-cols-[minmax(0,1.15fr)_minmax(0,0.85fr)_minmax(0,0.85fr)_minmax(0,1.15fr)_auto] gap-3 border-b border-[var(--ui-line)] bg-ink/[0.02] px-3 py-2 text-[10px] font-bold uppercase tracking-[0.12em] text-ink/40 sm:grid">
                <span>Key</span>
                <span>
                  Input{" "}
                  <span className="font-medium normal-case tracking-normal text-ink/30">
                    $/1M
                  </span>
                </span>
                <span>
                  Output{" "}
                  <span className="font-medium normal-case tracking-normal text-ink/30">
                    $/1M
                  </span>
                </span>
                <span>Per $1</span>
                <span className="sr-only">Save</span>
              </div>

              {visibleProviders.map((provider) => {
                const inputId = `llm_input:${provider.key}`;
                const outputId = `llm_output:${provider.key}`;
                const inputValue = Number(
                  draft[inputId] ?? provider.input?.unit_price_cents ?? 0,
                );
                const outputValue = Number(
                  draft[outputId] ?? provider.output?.unit_price_cents ?? 0,
                );
                const overridden = Boolean(
                  provider.input?.overridden || provider.output?.overridden,
                );
                const busyKey = `llm:${provider.key}`;
                return (
                  <div
                    key={provider.key}
                    className="grid gap-2 border-b border-[var(--ui-line)] px-3 py-3 last:border-b-0 sm:grid-cols-[minmax(0,1.15fr)_minmax(0,0.85fr)_minmax(0,0.85fr)_minmax(0,1.15fr)_auto] sm:items-center sm:gap-3"
                  >
                    <div className="min-w-0">
                      <p className="truncate text-[12px] font-bold text-ink">
                        {provider.key}
                      </p>
                      <p className="text-[10px] text-ink/35">
                        default{" "}
                        {provider.input ? usd(provider.input.default_cents) : "—"} input ·{" "}
                        {provider.output ? usd(provider.output.default_cents) : "—"} output
                        {overridden ? " · overridden" : ""}
                      </p>
                    </div>

                    <div>
                      <label
                        htmlFor={`llm-${provider.key}-input`}
                        className="mb-1 block text-[9px] font-bold uppercase tracking-[0.12em] text-ink/40 sm:hidden"
                      >
                        Input $/1M
                      </label>
                      {provider.input ? (
                        <input
                          id={`llm-${provider.key}-input`}
                          type="number"
                          min={0}
                          step="0.0001"
                          value={dollarsInput(
                            Number(
                              draft[inputId] ??
                                provider.input.unit_price_cents,
                            ),
                          )}
                          onChange={(e) =>
                            setDraft((prev) => ({
                              ...prev,
                              [inputId]: String(toCents(e.target.value)),
                            }))
                          }
                          className={`${INPUT} ${FOCUS_RING}`}
                          aria-label={`${provider.key} input rate in dollars per 1M tokens`}
                        />
                      ) : (
                        <p className="text-[12px] text-ink/30">—</p>
                      )}
                    </div>

                    <div>
                      <label
                        htmlFor={`llm-${provider.key}-output`}
                        className="mb-1 block text-[9px] font-bold uppercase tracking-[0.12em] text-ink/40 sm:hidden"
                      >
                        Output $/1M
                      </label>
                      {provider.output ? (
                        <input
                          id={`llm-${provider.key}-output`}
                          type="number"
                          min={0}
                          step="0.0001"
                          value={dollarsInput(
                            Number(
                              draft[outputId] ??
                                provider.output.unit_price_cents,
                            ),
                          )}
                          onChange={(e) =>
                            setDraft((prev) => ({
                              ...prev,
                              [outputId]: String(toCents(e.target.value)),
                            }))
                          }
                          className={`${INPUT} ${FOCUS_RING}`}
                          aria-label={`${provider.key} output rate in dollars per 1M tokens`}
                        />
                      ) : (
                        <p className="text-[12px] text-ink/30">—</p>
                      )}
                    </div>

                    <div className="text-[11px] leading-4 text-ink/45">
                      {provider.input ? (
                        <p>
                          input ≈{" "}
                          {perDollar(
                            Number.isFinite(inputValue) ? inputValue : 0,
                          )}
                        </p>
                      ) : null}
                      {provider.output ? (
                        <p>
                          output ≈{" "}
                          {perDollar(
                            Number.isFinite(outputValue) ? outputValue : 0,
                          )}
                        </p>
                      ) : null}
                    </div>

                    <button
                      type="button"
                      onClick={() => void saveLlm(provider)}
                      disabled={busy === busyKey}
                      className={`rounded-[2px] bg-deep-violet px-3 py-1.5 text-[11px] font-bold text-white transition hover:bg-deep-violet/90 disabled:opacity-50 ${FOCUS_RING}`}
                    >
                      {busy === busyKey ? "Saving…" : "Save"}
                    </button>
                  </div>
                );
              })}
            </div>
          </section>

          {/* Embeddings: separate rate card from chat tokens. */}
          <section className="panel p-4 sm:p-5" aria-labelledby="kind-embed">
            <div className="flex flex-wrap items-end justify-between gap-2">
              <div>
                <h2 id="kind-embed" className="text-[13px] font-bold text-ink">
                  Embedding token rates
                </h2>
                <p className="mt-1 text-[11px] leading-relaxed text-ink/50">
                  {KIND_HELP.embed_input}
                </p>
              </div>
              <p className="text-[10px] font-medium text-ink/35">
                $ per 1M tokens · charged through the wallet
              </p>
            </div>
            <div className="mt-3 overflow-hidden rounded-[2px] border border-[var(--ui-line)]">
              <div className="hidden grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)_minmax(0,1.4fr)_auto] gap-3 border-b border-[var(--ui-line)] bg-ink/[0.02] px-3 py-2 text-[10px] font-bold uppercase tracking-[0.12em] text-ink/40 sm:grid">
                <span>Provider family</span>
                <span>Input $/1M</span>
                <span>Means</span>
                <span className="sr-only">Save</span>
              </div>
              {embedRows.map((row) => {
                const id = `embed_input:${row.key}`;
                const value = Number(draft[id] ?? row.unit_price_cents);
                return (
                  <div
                    key={id}
                    className="grid gap-2 border-b border-[var(--ui-line)] px-3 py-2.5 last:border-b-0 sm:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)_minmax(0,1.4fr)_auto] sm:items-center sm:gap-3"
                  >
                    <div className="min-w-0">
                      <p className="truncate text-[12px] font-bold text-ink">{row.key}</p>
                      <p className="text-[10px] text-ink/35">
                        default {usd(row.default_cents)} / 1M{row.overridden ? " · overridden" : ""}
                      </p>
                    </div>
                    <input
                      type="number"
                      min={0}
                      step="0.0001"
                      value={dollarsInput(Number(draft[id] ?? row.unit_price_cents))}
                      onChange={(e) =>
                        setDraft((prev) => ({ ...prev, [id]: String(toCents(e.target.value)) }))
                      }
                      className={`${INPUT} ${FOCUS_RING}`}
                      aria-label={`${row.key} embedding input rate in dollars per 1M tokens`}
                    />
                    <p className="text-[11px] text-ink/45">
                      {explain(row.kind, Number.isFinite(value) ? value : 0)}
                    </p>
                    <button
                      type="button"
                      onClick={() => void save(row)}
                      disabled={busy === id}
                      className={`rounded-[2px] bg-deep-violet px-3 py-1.5 text-[11px] font-bold text-white transition hover:bg-deep-violet/90 disabled:opacity-50 ${FOCUS_RING}`}
                    >
                      {busy === id ? "Saving…" : "Save"}
                    </button>
                  </div>
                );
              })}
            </div>
          </section>

          {/* Exact per-model overrides saved by the admin or official table. */}
          <section className="panel p-4 sm:p-5" aria-labelledby="model-overrides">
            <div className="flex flex-wrap items-end justify-between gap-2">
              <div>
                <h2 id="model-overrides" className="text-[13px] font-bold text-ink">
                  Per-model overrides
                </h2>
                <p className="mt-1 max-w-2xl text-[11px] leading-relaxed text-ink/50">
                  Exact <code className="rounded bg-ink/[0.05] px-1">provider:model</code> rates
                  beat the family rate for that model only. Apply one from the official OpenRouter
                  table below or edit any saved override here.
                </p>
              </div>
              <p className="text-[10px] font-medium text-ink/35">
                {modelOverrides.length} saved
              </p>
            </div>
            {modelOverrides.length === 0 ? (
              <p className="mt-3 rounded-[2px] bg-ink/[0.03] px-3 py-4 text-center text-[11px] text-ink/40">
                No model-specific rates yet — every model uses its provider family rate.
              </p>
            ) : (
              <div className="mt-3 overflow-hidden rounded-[2px] border border-[var(--ui-line)]">
                <div className="hidden grid-cols-[minmax(0,1.7fr)_minmax(0,0.7fr)_minmax(0,0.9fr)_auto] gap-3 border-b border-[var(--ui-line)] bg-ink/[0.02] px-3 py-2 text-[10px] font-bold uppercase tracking-[0.12em] text-ink/40 sm:grid">
                  <span>Model key</span>
                  <span>Meter</span>
                  <span>Rate $/1M</span>
                  <span className="sr-only">Save</span>
                </div>
                {modelOverrides.map((row) => {
                  const id = `${row.kind}:${row.key}`;
                  return (
                    <div
                      key={id}
                      className="grid gap-2 border-b border-[var(--ui-line)] px-3 py-2.5 last:border-b-0 sm:grid-cols-[minmax(0,1.7fr)_minmax(0,0.7fr)_minmax(0,0.9fr)_auto] sm:items-center sm:gap-3"
                    >
                      <div className="min-w-0">
                        <p className="truncate text-[12px] font-bold text-ink" title={row.key}>
                          {row.key}
                        </p>
                        <p className="text-[10px] text-ink/35">
                          family {row.family ?? row.key.split(":")[0]} default{" "}
                          {usd(row.default_cents)} / 1M
                        </p>
                      </div>
                      <p className="text-[11px] text-ink/55">
                        {row.kind === "llm_input"
                          ? "LLM input"
                          : row.kind === "llm_output"
                            ? "LLM output"
                            : row.kind === "embed_input"
                              ? "Embedding"
                              : row.kind === "asr_minute_cost"
                                ? "ASR provider cost"
                                : "TTS provider cost"}
                      </p>
                      <input
                        type="number"
                        min={0}
                        step="0.0001"
                        value={dollarsInput(Number(draft[id] ?? row.unit_price_cents))}
                        onChange={(e) =>
                          setDraft((prev) => ({ ...prev, [id]: String(toCents(e.target.value)) }))
                        }
                        className={`${INPUT} ${FOCUS_RING}`}
                        aria-label={`${row.key} ${row.kind} rate in dollars per 1M tokens`}
                      />
                      <button
                        type="button"
                        onClick={() => void save(row)}
                        disabled={busy === id}
                        className={`rounded-[2px] bg-deep-violet px-3 py-1.5 text-[11px] font-bold text-white transition hover:bg-deep-violet/90 disabled:opacity-50 ${FOCUS_RING}`}
                      >
                        {busy === id ? "Saving…" : "Save"}
                      </button>
                    </div>
                  );
                })}
              </div>
            )}
          </section>

          <section className="panel p-4 sm:p-5" aria-labelledby="official-prices">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="min-w-0">
                <h2 id="official-prices" className="text-[13px] font-bold text-ink">
                  Official OpenRouter prices
                </h2>
                <p className="mt-1 max-w-2xl text-[11px] leading-relaxed text-ink/50">
                  What OpenRouter publishes for each model ($ per 1M tokens), next to what we
                  charge the tenant. Reference data only — use “Apply” for one model or “Sync
                  configured” to save exact
                  <code className="mx-1 rounded bg-ink/[0.05] px-1">openrouter:model</code>
                  overrides; nothing is applied automatically.
                  {official?.fetched_at ? ` Updated ${new Date(official.fetched_at).toLocaleString()}.` : ""}
                </p>
              </div>
              <div className="flex items-center gap-2">
                <span
                  className={`rounded-full px-2.5 py-1 text-[10px] font-bold uppercase tracking-wide ${
                    official?.source === "openrouter"
                      ? "bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200"
                      : official?.source === "unavailable"
                        ? "bg-red-50 text-red-700 ring-1 ring-red-200"
                        : "bg-ink/[0.05] text-ink/50"
                  }`}
                >
                  {official?.source === "openrouter"
                    ? `${official.models.length} models`
                    : official?.source === "unavailable"
                      ? "unavailable"
                      : "loading…"}
                </span>
                <button
                  type="button"
                  onClick={() => void syncOfficial()}
                  disabled={syncingOfficial || officialBusy}
                  className={`rounded-[2px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-3 py-1.5 text-[11px] font-semibold text-ink/60 transition hover:border-deep-violet hover:text-deep-violet disabled:opacity-50 ${FOCUS_RING}`}
                  title="Save exact provider:model overrides from official prices for configured OpenRouter models"
                >
                  {syncingOfficial ? "Syncing…" : "Sync configured"}
                </button>
                <button
                  type="button"
                  onClick={() => loadOfficial(true)}
                  disabled={officialBusy}
                  className={`rounded-[2px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-3 py-1.5 text-[11px] font-semibold text-ink/60 transition hover:border-deep-violet hover:text-deep-violet disabled:opacity-50 ${FOCUS_RING}`}
                >
                  {officialBusy ? "Refreshing…" : "Refresh"}
                </button>
              </div>
            </div>

            {official && official.models.length > 0 && (
              <>
                <div className="mt-3 flex flex-wrap items-center gap-2">
                  <input
                    value={officialQuery}
                    onChange={(e) => setOfficialQuery(e.target.value)}
                    placeholder="Search a model…"
                    aria-label="Search official prices"
                    className={`${INPUT} max-w-xs ${FOCUS_RING}`}
                  />
                  <p className="text-[10.5px] text-ink/40">
                    You charge the tenant {usd(ourChargeIn)} input / {usd(ourChargeOut)} output per 1M
                    {marginBp > 0 ? ` (margin ${(marginBp / 100).toFixed(0)}%)` : ""}.
                  </p>
                </div>
                <div className="mt-3 overflow-x-auto rounded-[2px] border border-[var(--ui-line)]">
                  <table className="w-full min-w-[760px] text-[12px]">
                    <thead>
                      <tr className="border-b border-[var(--ui-line)] bg-ink/[0.02] text-left text-[10px] font-bold uppercase tracking-[0.12em] text-ink/40">
                        <th className="px-3 py-2">Model</th>
                        <th className="px-3 py-2 text-right">Official input</th>
                        <th className="px-3 py-2 text-right">Official output</th>
                        <th className="px-3 py-2 text-right">You charge input</th>
                        <th className="px-3 py-2 text-right">You charge output</th>
                        <th className="px-3 py-2">Verdict</th>
                        <th className="px-3 py-2">Rate</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[var(--ui-line)]">
                      {officialModels.slice(0, OFFICIAL_SHOWN).map((model) => {
                        const overrideKey = `openrouter:${model.id}`;
                        const chargeIn = modelRateCents(model.id, "llm_input") * multiplier;
                        const chargeOut = modelRateCents(model.id, "llm_output") * multiplier;
                        const verdict = priceVerdict(
                          model.input_cents_per_million,
                          model.output_cents_per_million,
                          chargeIn,
                          chargeOut,
                        );
                        const savedIn = rows.find(
                          (r) => r.kind === "llm_input" && r.key === overrideKey,
                        );
                        const savedOut = rows.find(
                          (r) => r.kind === "llm_output" && r.key === overrideKey,
                        );
                        const applied =
                          Boolean(savedIn && savedOut) &&
                          Math.abs((savedIn?.unit_price_cents ?? 0) - model.input_cents_per_million) < 0.01 &&
                          Math.abs((savedOut?.unit_price_cents ?? 0) - model.output_cents_per_million) < 0.01;
                        return (
                          <tr key={model.id} className="hover:bg-ink/[0.02]">
                            <td className="max-w-[280px] px-3 py-2">
                              <p className="truncate font-semibold text-ink" title={model.id}>
                                {model.id}
                              </p>
                              <p className="truncate text-[10px] text-ink/35">{model.name}</p>
                            </td>
                            <td className="px-3 py-2 text-right tabular-nums text-ink/70">
                              {usd(model.input_cents_per_million)}
                            </td>
                            <td className="px-3 py-2 text-right tabular-nums text-ink/70">
                              {usd(model.output_cents_per_million)}
                            </td>
                            <td className="px-3 py-2 text-right tabular-nums text-ink/50">
                              {usd(chargeIn)}
                              {savedIn ? <span className="ml-1 text-[9px] font-bold text-deep-violet">exact</span> : null}
                            </td>
                            <td className="px-3 py-2 text-right tabular-nums text-ink/50">
                              {usd(chargeOut)}
                              {savedOut ? <span className="ml-1 text-[9px] font-bold text-deep-violet">exact</span> : null}
                            </td>
                            <td className="px-3 py-2">
                              {verdict ? (
                                <span className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${verdict.className}`}>
                                  {verdict.label}
                                </span>
                              ) : (
                                <span className="text-[10px] text-ink/30">free</span>
                              )}
                            </td>
                            <td className="px-3 py-2">
                              <button
                                type="button"
                                onClick={() => void applyOfficial(model)}
                                disabled={applied || applyingOfficial !== null || overrideKey.length > 120}
                                className={`rounded-[2px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-2.5 py-1 text-[10.5px] font-bold text-ink/65 transition hover:border-deep-violet hover:text-deep-violet disabled:opacity-45 ${FOCUS_RING}`}
                                title={
                                  overrideKey.length > 120
                                    ? "Model id is too long for an override key"
                                    : `Save exact rates for ${overrideKey}`
                                }
                              >
                                {applied
                                  ? "Applied"
                                  : applyingOfficial === model.id
                                    ? "Saving…"
                                    : "Apply"}
                              </button>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
                {officialModels.length > OFFICIAL_SHOWN && (
                  <p className="mt-2 text-[10.5px] text-ink/40">
                    Showing {OFFICIAL_SHOWN} of {officialModels.length} models
                    {officialQuery ? ` matching “${officialQuery}”` : ""} — search to narrow it.
                  </p>
                )}
              </>
            )}

            {official?.source === "unavailable" && (
              <p className="mt-3 rounded-[2px] border border-red-200 bg-red-50 px-3 py-2 text-[11.5px] font-medium text-red-700">
                Could not load OpenRouter’s price list
                {official.error ? `: ${official.error}` : "."} Our own rates above are unaffected.
              </p>
            )}
          </section>

          {voiceGroups.map((group) => (
            <section key={group.kind} className="panel p-4 sm:p-5" aria-labelledby={`kind-${group.kind}`}>
              <h2 id={`kind-${group.kind}`} className="text-[13px] font-bold text-ink">{group.label}</h2>
              <p className="mt-1 text-[11px] leading-relaxed text-ink/50">{KIND_HELP[group.kind]}</p>
              <div className="mt-3 overflow-hidden rounded-[2px] border border-[var(--ui-line)]">
                <div className="hidden grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)_minmax(0,1.4fr)_auto] gap-3 border-b border-[var(--ui-line)] bg-ink/[0.02] px-3 py-2 text-[10px] font-bold uppercase tracking-[0.12em] text-ink/40 sm:grid">
                  <span>Key</span>
                  <span>Rate ({
                    group.kind === "asr_minute" || group.kind === "asr_minute_cost"
                      ? "US $/min"
                      : "US $/1k chars"
                  })</span>
                  <span>Means</span>
                  <span className="sr-only">Save</span>
                </div>
                {group.rows.map((row) => {
                  const id = `${row.kind}:${row.key}`;
                  const value = Number(draft[id] ?? row.unit_price_cents);
                  return (
                    <div
                      key={id}
                      className="grid gap-2 border-b border-[var(--ui-line)] px-3 py-2.5 last:border-b-0 sm:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)_minmax(0,1.4fr)_auto] sm:items-center sm:gap-3"
                    >
                      <div className="min-w-0">
                        <p className="truncate text-[12px] font-bold text-ink">{row.key}</p>
                        <p className="text-[10px] text-ink/35">
                          default {usd(row.default_cents)}{row.overridden ? " · overridden" : ""}
                        </p>
                      </div>
                      <input
                        type="number"
                        min={0}
                        step="0.0001"
                        value={dollarsInput(Number(draft[id] ?? row.unit_price_cents))}
                        onChange={(e) =>
                          setDraft((prev) => ({ ...prev, [id]: String(toCents(e.target.value)) }))
                        }
                        className={`${INPUT} ${FOCUS_RING}`}
                        aria-label={`${row.label} ${row.key} rate in dollars`}
                      />
                      <p className="text-[11px] text-ink/45">{explain(row.kind, Number.isFinite(value) ? value : 0)}</p>
                      <button
                        type="button"
                        onClick={() => save(row)}
                        disabled={busy === id}
                        className={`rounded-[2px] bg-deep-violet px-3 py-1.5 text-[11px] font-bold text-white transition hover:bg-deep-violet/90 disabled:opacity-50 ${FOCUS_RING}`}
                      >
                        {busy === id ? "Saving…" : "Save"}
                      </button>
                    </div>
                  );
                })}
              </div>
            </section>
          ))}
        </div>
      )}

      <p className="pb-2 text-center text-[11px] text-ink/25">
        LLM/embedding rates are provider-cost inputs; the tenant pays them × the margin multiplier.
        Voice retail rates (ASR per started minute, TTS per 1k characters) are charged post-paid in
        exact micro-USD (1 cent = 10,000 micro-USD; no per-call cent rounding). Voice provider-cost
        rates (separate cards) are booked to finance actual cost. Keep both reconciled with invoices.
      </p>
    </div>
  );
}
