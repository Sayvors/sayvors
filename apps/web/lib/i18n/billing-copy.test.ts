import { describe, expect, it } from "vitest";
import en from "./en";
import ar from "./ar";

/** All user-facing billing strings, flattened to one path -> string map. */
function billingStrings(dict: typeof en): Record<string, string> {
  const out: Record<string, string> = {};
  function walk(prefix: string, value: unknown): void {
    if (typeof value === "string") {
      out[prefix] = value;
      return;
    }
    if (value && typeof value === "object") {
      for (const [key, child] of Object.entries(value)) {
        walk(`${prefix}.${key}`, child);
      }
    }
  }
  walk("billing", dict.dashboard.billing);
  return out;
}

const EN_BILLING = billingStrings(en);
const AR_BILLING = billingStrings(ar);

// Product-internal infrastructure and roles must never surface in the UI.
const FORBIDDEN = [
  "postgres",
  "redis",
  "llm",
  "source of truth",
  "per-call",
  "operator",
  "contact support",
];

describe("billing copy", () => {
  it("keeps EN and AR billing keys in parity", () => {
    expect(Object.keys(AR_BILLING).sort()).toEqual(Object.keys(EN_BILLING).sort());
    for (const [key, value] of Object.entries(EN_BILLING)) {
      expect(value.trim(), `EN ${key}`).not.toBe("");
      expect(AR_BILLING[key].trim(), `AR ${key}`).not.toBe("");
    }
  });

  it("uses plain wording with no system names or dead-end support contact", () => {
    for (const [locale, strings] of [
      ["en", EN_BILLING],
      ["ar", AR_BILLING],
    ] as const) {
      for (const [key, value] of Object.entries(strings)) {
        const lower = value.toLowerCase();
        for (const term of FORBIDDEN) {
          // "SC means Sayvors Credits..." is the intentional explanation.
          expect(lower.includes(term), `${locale} ${key} contains "${term}"`).toBe(false);
        }
      }
    }
  });

  it("explains SC and says what the credit buys", () => {
    expect(EN_BILLING["billing.scNote"]).toMatch(/^SC means Sayvors Credits/);
    expect(AR_BILLING["billing.scNote"]).toContain("SC");
    for (const text of [
      EN_BILLING["billing.scNote"],
      EN_BILLING["billing.ledgerDesc"],
      EN_BILLING["billing.credit.subtitle1"],
      EN_BILLING["billing.topup.creditDesc"],
    ]) {
      expect(text).toMatch(/AI repl|credit/i);
      expect(text).toMatch(/analy|report|chat/i);
    }
  });

  it("describes trial credit without promising an unsupported top-up path", () => {
    for (const strings of [EN_BILLING, AR_BILLING]) {
      expect(strings["billing.trialDesc"]).toMatch(/trial|تجرب/i);
      expect(strings["billing.lowBalance"]).not.toMatch(/contact support| الدعم/i);
    }
  });
});
