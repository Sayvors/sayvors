"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  fetchPricing,
  savePricing,
  type PricingKind,
  type PricingRateRow,
} from "@/lib/pricing-api";

const FOCUS_RING =
  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-deep-violet";
const INPUT =
  "w-full rounded-[2px] border border-[var(--ui-line-strong)] bg-[var(--ui-surface)] px-3 py-2 text-[12px] tabular-nums text-ink outline-none transition focus:border-deep-violet";

const VOICE_KINDS: PricingKind[] = ["asr_minute", "tts_kchar"];
const KIND_HELP: Record<PricingKind, string> = {
  llm_input: "What the tenant pays for prompt tokens. Defaults are provider pass-through.",
  llm_output: "What the tenant pays for completion tokens.",
  asr_minute: "Charged per started minute of audio. 0 = voice transcription is free.",
  tts_kchar: "Charged per 1,000 characters spoken. 0 = voice replies are free.",
  sc_per_usd: "Sayvors Credits per US dollar. 1,000 means 1 SC = $0.001.",
  margin_bp: "Target gross margin in basis points. 6,000 = 60% (2.5x cost).",
  infra_cost_micro_usd: "Attributable infrastructure cost added to every billable call, in micro-USD.",
};
const LLM_HELP =
  "Prompt and completion rates in one row. Defaults are provider pass-through; 0 turns a meter off.";

type LlmProvider = {
  key: string;
  label: string;
  input?: PricingRateRow;
  output?: PricingRateRow;
};

const usd = (cents: number) => `$${(cents / 100).toFixed(cents < 100 ? 4 : 2)}`;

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
  if (kind === "llm_input" || kind === "llm_output") {
    const tokensPerDollar = (1_000_000 * 100) / cents;
    const perMillion = `$${(cents / 100).toFixed(cents % 1 === 0 ? 2 : 4)} per 1M`;
    return `${perMillion} · ≈ ${tokensPerDollar >= 1_000_000
      ? `${(tokensPerDollar / 1_000_000).toFixed(2)}M`
      : `${Math.round(tokensPerDollar / 1000)}k`} tokens per $1`;
  }
  if (kind === "asr_minute") return `$${(cents / 100).toFixed(2)} per minute · ${usd(cents * 60)} per audio hour`;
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

  const llmProviders = useMemo(() => {
    const byKey = new Map<string, LlmProvider>();
    for (const row of rows) {
      if (row.kind !== "llm_input" && row.kind !== "llm_output") continue;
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
        <b className="font-bold text-ink">How the math works:</b> a call costs
        <code className="mx-1 rounded bg-ink/[0.05] px-1">prompt_tokens / 1M × input rate</code>
        +
        <code className="mx-1 rounded bg-ink/[0.05] px-1">completion_tokens / 1M × output rate</code>,
        rounded up to the next cent. Voice is post-paid: minutes × the ASR rate, charged after the
        note is transcribed. A rate of <b className="font-bold">0</b> means that meter is off.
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
                    ¢/1M
                  </span>
                </span>
                <span>
                  Output{" "}
                  <span className="font-medium normal-case tracking-normal text-ink/30">
                    ¢/1M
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
                        default {provider.input?.default_cents ?? "—"}¢ in ·{" "}
                        {provider.output?.default_cents ?? "—"}¢ out
                        {overridden ? " · overridden" : ""}
                      </p>
                    </div>

                    <div>
                      <label
                        htmlFor={`llm-${provider.key}-input`}
                        className="mb-1 block text-[9px] font-bold uppercase tracking-[0.12em] text-ink/40 sm:hidden"
                      >
                        Input ¢/1M
                      </label>
                      {provider.input ? (
                        <input
                          id={`llm-${provider.key}-input`}
                          type="number"
                          min={0}
                          step="0.01"
                          value={
                            draft[inputId] ??
                            String(provider.input.unit_price_cents)
                          }
                          onChange={(e) =>
                            setDraft((prev) => ({
                              ...prev,
                              [inputId]: e.target.value,
                            }))
                          }
                          className={`${INPUT} ${FOCUS_RING}`}
                          aria-label={`${provider.key} input rate in cents per 1M tokens`}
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
                        Output ¢/1M
                      </label>
                      {provider.output ? (
                        <input
                          id={`llm-${provider.key}-output`}
                          type="number"
                          min={0}
                          step="0.01"
                          value={
                            draft[outputId] ??
                            String(provider.output.unit_price_cents)
                          }
                          onChange={(e) =>
                            setDraft((prev) => ({
                              ...prev,
                              [outputId]: e.target.value,
                            }))
                          }
                          className={`${INPUT} ${FOCUS_RING}`}
                          aria-label={`${provider.key} output rate in cents per 1M tokens`}
                        />
                      ) : (
                        <p className="text-[12px] text-ink/30">—</p>
                      )}
                    </div>

                    <div className="text-[11px] leading-4 text-ink/45">
                      {provider.input ? (
                        <p>
                          in ≈{" "}
                          {perDollar(
                            Number.isFinite(inputValue) ? inputValue : 0,
                          )}
                        </p>
                      ) : null}
                      {provider.output ? (
                        <p>
                          out ≈{" "}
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

          {voiceGroups.map((group) => (
            <section key={group.kind} className="panel p-4 sm:p-5" aria-labelledby={`kind-${group.kind}`}>
              <h2 id={`kind-${group.kind}`} className="text-[13px] font-bold text-ink">{group.label}</h2>
              <p className="mt-1 text-[11px] leading-relaxed text-ink/50">{KIND_HELP[group.kind]}</p>
              <div className="mt-3 overflow-hidden rounded-[2px] border border-[var(--ui-line)]">
                <div className="hidden grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)_minmax(0,1.4fr)_auto] gap-3 border-b border-[var(--ui-line)] bg-ink/[0.02] px-3 py-2 text-[10px] font-bold uppercase tracking-[0.12em] text-ink/40 sm:grid">
                  <span>Key</span>
                  <span>Rate ({group.kind === "asr_minute" ? "US ¢/min" : "US ¢/1k chars"})</span>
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
                          default {row.default_cents}¢{row.overridden ? " · overridden" : ""}
                        </p>
                      </div>
                      <input
                        type="number"
                        min={0}
                        step="0.01"
                        value={draft[id] ?? String(row.unit_price_cents)}
                        onChange={(e) => setDraft((prev) => ({ ...prev, [id]: e.target.value }))}
                        className={`${INPUT} ${FOCUS_RING}`}
                        aria-label={`${row.label} ${row.key} rate in cents`}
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
        Rates are what the tenant is charged, not what the provider charges you. Use the margin you
        want; the defaults are pass-through.
      </p>
    </div>
  );
}
