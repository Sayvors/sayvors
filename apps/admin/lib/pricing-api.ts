"use client";

import { adminFetch } from "@/lib/admin-api";

export type PricingKind =
  | "llm_input"
  | "llm_output"
  | "embed_input"
  | "asr_minute"
  | "asr_minute_cost"
  | "tts_kchar"
  | "tts_kchar_cost"
  | "sc_per_usd"
  | "margin_bp"
  | "infra_cost_micro_usd";

export interface PricingRateRow {
  kind: PricingKind;
  key: string;
  label: string;
  unit: string;
  unit_price_cents: number;
  default_cents: number;
  overridden: boolean;
  scope?: "family" | "model";
  family?: string;
}

export async function fetchPricing(): Promise<PricingRateRow[]> {
  return adminFetch<PricingRateRow[]>("/api/v1/admin/pricing");
}

export interface OfficialModelPrice {
  id: string;
  name: string;
  input_cents_per_million: number;
  output_cents_per_million: number;
}

export interface OfficialPricesResponse {
  source: "openrouter" | "unavailable" | string;
  fetched_at: string | null;
  models: OfficialModelPrice[];
  error?: string;
}

/** OpenRouter's published prices. Reference only — never used to bill. */
export async function fetchOfficialPrices(
  refresh = false,
): Promise<OfficialPricesResponse> {
  return adminFetch<OfficialPricesResponse>(
    `/api/v1/admin/pricing/official?refresh=${refresh ? "true" : "false"}`,
  );
}

export interface OfficialSyncResult {
  source: string;
  fetched_at: string | null;
  updated: number;
  missing: string[];
  error?: string;
}

/** Apply official OpenRouter prices to configured OpenRouter models. */
export async function syncOfficialPricing(
  refresh = false,
): Promise<OfficialSyncResult> {
  return adminFetch<OfficialSyncResult>(
    `/api/v1/admin/pricing/official/sync?refresh=${refresh ? "true" : "false"}`,
    { method: "POST" },
  );
}

export async function savePricing(
  kind: PricingKind,
  key: string,
  unitPriceCents: number,
): Promise<PricingRateRow> {
  return adminFetch<PricingRateRow>("/api/v1/admin/pricing", {
    method: "PUT",
    body: JSON.stringify({
      kind,
      key,
      unit_price_cents: unitPriceCents,
    }),
  });
}
