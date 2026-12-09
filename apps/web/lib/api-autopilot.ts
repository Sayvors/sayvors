"use client";

import { apiFetch } from "./api-rag";

export type PilotState = "on" | "off" | "mixed" | "none";

export interface PilotChannel {
  id: string;
  display_name: string | null;
  enabled: boolean;
  approval_mode: string;
  platform: string;
}

/**
 * Auto Pilot is a global switch over every connected channel:
 * - Google reviews: ON = enabled + approval_mode "auto" (instant AI replies),
 *   OFF = enabled + approval (every reply waits for approval).
 * - X: ON/OFF = the channel's Autopilot for mentions (like/reply decisions;
 *   DM replies keep their own switch in the X hub).
 * Per-channel fine-tuning stays on each channel's own pages.
 */
export async function fetchPilotChannels(): Promise<PilotChannel[]> {
  const data = await apiFetch("/api/v1/channels?limit=100");
  const rows: { id: string; display_name: string | null; platform: string }[] = (
    data.channels ?? []
  );
  const google = rows.filter((c) => c.platform === "google_reviews");
  const x = rows.filter((c) => c.platform === "x");

  const googleChannels = google.map(async (c) => {
    try {
      const cfg = await apiFetch(`/api/v1/channels/${c.id}/autoreply`);
      return {
        id: c.id,
        display_name: c.display_name,
        enabled: !!cfg.enabled,
        approval_mode: cfg.approval_mode ?? "auto",
        platform: c.platform,
      };
    } catch {
      return { id: c.id, display_name: c.display_name, enabled: false, approval_mode: "auto", platform: c.platform };
    }
  });
  const xChannels = x.map(async (c) => {
    try {
      const auto = await apiFetch(`/api/v1/channels/x/automation?channel_id=${encodeURIComponent(c.id)}`);
      return {
        id: c.id,
        display_name: c.display_name,
        enabled: !!auto.enabled,
        // No approval concept for X: enabled means the AI acts on its own.
        approval_mode: "auto",
        platform: c.platform,
      };
    } catch {
      return { id: c.id, display_name: c.display_name, enabled: false, approval_mode: "auto", platform: c.platform };
    }
  });
  return Promise.all([...googleChannels, ...xChannels]);
}

export function derivePilotState(channels: PilotChannel[]): PilotState {
  if (channels.length === 0) return "none";
  const on = channels.filter((c) => c.enabled && c.approval_mode !== "approval").length;
  if (on === channels.length) return "on";
  if (on === 0) return "off";
  return "mixed";
}

export async function setPilot(on: boolean, channels: PilotChannel[]): Promise<void> {
  await Promise.all(
    channels.map((c) =>
      c.platform === "x"
        ? apiFetch(`/api/v1/channels/x/automation?channel_id=${encodeURIComponent(c.id)}`, {
            method: "PUT",
            body: JSON.stringify({ enabled: on }),
          })
        : apiFetch(`/api/v1/channels/${c.id}/autoreply`, {
            method: "PUT",
            body: JSON.stringify({
              enabled: true,
              approval_mode: on ? "auto" : "approval",
            }),
          })
    )
  );
}
