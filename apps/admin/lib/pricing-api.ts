"use client";

import { adminFetch } from "@/lib/admin-api";

export type PricingKind =
  | "llm_input"
  | "llm_output"
  | "embed_input"
  | "asr_minute"
  | "tts_kchar"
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
