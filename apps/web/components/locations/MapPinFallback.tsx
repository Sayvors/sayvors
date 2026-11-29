"use client";

import Image from "next/image";
import { useState } from "react";

import { apiFetch } from "@/lib/api-rag";
import type { LatLng } from "./LocationPinMap";

/**
 * No-map pin fallback.
 *
 * The draggable map is the nicer path, but it needs the Maps JavaScript key.
 * A tenant can always paste a Google Maps share link or coordinates instead;
 * the API resolves both to lat/lng and the create payload uses the same pin.
 */
export default function MapPinFallback({
  value,
  onChange,
}: {
  value: LatLng | null;
  onChange: (pin: LatLng | null) => void;
}) {
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const apply = async () => {
    const text = input.trim();
    if (!text || busy) return;
    setBusy(true);
    setError(null);
    try {
      const row = (await apiFetch("/api/v1/locations/map-pin", {
        method: "POST",
        body: JSON.stringify({ value: text }),
      })) as { latitude?: unknown; longitude?: unknown };
      if (typeof row?.latitude !== "number" || typeof row?.longitude !== "number") {
        throw new Error("That link did not return a location.");
      }
      onChange({ lat: row.latitude, lng: row.longitude });
      setInput("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not read that location.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="rounded-[8px] border border-ink/[0.08] p-3.5 dark:border-fog/[0.08]">
      <p className="text-[12px] font-semibold text-ink dark:text-fog">
        Can&apos;t use the map?
      </p>
      <p className="mt-0.5 text-[10.5px] leading-relaxed text-ink/45 dark:text-fog/45">
        Paste a Google Maps link (short or full) or coordinates like
        24.7136, 46.6753. We only read the location.
      </p>

      <form
        className="mt-2 flex flex-col gap-2 sm:flex-row"
        onSubmit={(event) => {
          event.preventDefault();
          void apply();
        }}
      >
        <label className="sr-only" htmlFor="map-pin-fallback">
          Google Maps link or coordinates
        </label>
        <input
          id="map-pin-fallback"
          value={input}
          onChange={(event) => setInput(event.target.value)}
          placeholder="https://maps.app.goo.gl/... or 24.7136, 46.6753"
          className="input-field min-w-0 flex-1"
          maxLength={2048}
          autoComplete="off"
          aria-describedby="map-pin-fallback-help"
          disabled={busy}
        />
        <button
          type="submit"
          className="btn-secondary shrink-0"
          disabled={busy || !input.trim()}
        >
          {busy ? "Reading..." : "Use pin"}
        </button>
      </form>

      <p
        id="map-pin-fallback-help"
        className="mt-1.5 text-[10.5px] text-ink/40 dark:text-fog/40"
      >
        No map key needed. The pin is only used to place this location.
      </p>

      <details
        open
        className="mt-3 rounded-[6px] border border-ink/[0.08] bg-ink/[0.015] p-2.5 dark:border-fog/[0.08] dark:bg-fog/[0.03]"
      >
        <summary className="cursor-pointer text-[11px] font-semibold text-ink/70 dark:text-fog/70">
          Where do I copy the URL from?
        </summary>
        <div className="relative mt-2 overflow-hidden rounded-[4px] border border-ink/[0.08] dark:border-fog/[0.08]">
          <Image
            src="/locations/google-maps-url-guide.png"
            alt="Google Maps page with the browser address bar highlighted"
            width={1668}
            height={600}
            className="h-auto w-full"
          />
          <span
            aria-hidden
            className="pointer-events-none absolute rounded-[3px] border-2 border-[#FF4F6E]"
            style={{ left: "3.6%", top: "1.2%", width: "96%", height: "4.2%" }}
          />
          <span
            className="absolute rounded-full bg-[#FF4F6E] px-2 py-0.5 text-[9px] font-bold text-white shadow-sm"
            style={{ left: "3.6%", top: "6.2%" }}
          >
            1. Copy this URL
          </span>
        </div>
        <p className="mt-2 text-[10.5px] leading-relaxed text-ink/45 dark:text-fog/45">
          Open your business on Google Maps, copy the full URL from the address
          bar (highlighted), and paste it above. On mobile, use Share → Copy
          link.
        </p>
      </details>

      {error && (
        <p
          role="alert"
          className="mt-2 rounded-[6px] border border-amber-200 bg-amber-50 px-2.5 py-2 text-[11.5px] text-amber-800 dark:border-amber-500/25 dark:bg-amber-500/10 dark:text-amber-200"
        >
          {error}
        </p>
      )}

      {value && (
        <div className="mt-2 flex flex-wrap items-center justify-between gap-2 rounded-[6px] border border-emerald-200 bg-emerald-50 px-2.5 py-2 dark:border-emerald-500/25 dark:bg-emerald-500/10">
          <p className="text-[11.5px] font-semibold text-emerald-800 dark:text-emerald-200">
            Pin set: {value.lat.toFixed(6)}, {value.lng.toFixed(6)}
          </p>
          <button
            type="button"
            onClick={() => {
              onChange(null);
              setInput("");
              setError(null);
            }}
            className="text-[10.5px] font-bold text-emerald-700 underline underline-offset-2 hover:text-emerald-900 dark:text-emerald-300"
          >
            Clear pin
          </button>
        </div>
      )}
    </div>
  );
}
