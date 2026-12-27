"use client";

import { useState } from "react";
import Link from "next/link";

import { apiFetch } from "@/lib/api-rag";
import PlatformMark from "@/components/channels/PlatformMark";

/**
 * Start the X OAuth flow. The backend owns the state, PKCE verifier and token
 * exchange; this page only asks for the authorize URL and leaves the app.
 */
export default function XConnectPage() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function connect() {
    setBusy(true);
    setError(null);
    try {
      const data = await apiFetch("/api/v1/channels/x/connect", {
        method: "POST",
      });
      if (typeof data?.authorize_url !== "string") {
        throw new Error("The server did not return an X authorization URL.");
      }
      window.location.href = data.authorize_url;
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not start X connect.");
      setBusy(false);
    }
  }

  return (
    <div className="w-full max-w-lg px-4 py-4 sm:px-6 sm:py-6">
      <div className="rounded-[8px] border border-ink/[0.06] bg-white p-5 dark:border-fog/[0.06] dark:bg-ink">
        <div className="flex items-center gap-3">
          <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-[8px] border border-ink/[0.06] bg-white dark:border-fog/[0.08] dark:bg-ink">
            <PlatformMark platform="x" size={22} />
          </div>
          <div>
            <h1 className="text-[18px] font-bold text-ink dark:text-fog">
              Connect X
            </h1>
            <p className="text-[12px] text-ink/65 dark:text-fog/65">
              Sign in to the X account this business uses.
            </p>
          </div>
        </div>

        <p className="mt-4 text-[13px] leading-relaxed text-ink/60 dark:text-fog/60">
          Sayvors reads and answers this account&apos;s DMs and mentions, and
          can publish Posts you approve. You&apos;ll be sent to X to sign in
          and approve the access, then brought back here.
        </p>

        {error && (
          <p
            role="alert"
            className="mt-4 rounded-[8px] border border-red-200 bg-red-50 p-3 text-[12px] font-semibold text-red-700"
          >
            {error}
          </p>
        )}

        <button
          onClick={() => void connect()}
          disabled={busy}
          className="mt-5 w-full rounded-[8px] bg-deep-violet px-6 py-3 text-[13px] font-bold text-white shadow-lg shadow-deep-violet/25 transition hover:bg-deep-violet/90 active:scale-[0.98] disabled:opacity-60"
        >
          {busy ? "Opening X…" : "Connect X"}
        </button>

        <Link
          href="/dashboard/channels"
          className="mt-3 block text-center text-[12px] font-semibold text-ink/65 underline underline-offset-2 dark:text-fog/65"
        >
          Back to channels
        </Link>
      </div>
    </div>
  );
}
