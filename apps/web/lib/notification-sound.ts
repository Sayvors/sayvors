"use client";

/* Notification chime.
 *
 * Synthesised with Web Audio instead of shipping an audio asset: two short
 * sine notes, no download, no cache. Browsers start the AudioContext
 * suspended until a user gesture, so `unlockNotificationSound` is attached
 * once to the first pointer/key event.
 *
 * The callers decide *when* a notification is new; this module only guards
 * the mechanical rules:
 *   - never play while the tab is hidden (a backlog must not greet someone
 *     returning after hours with a burst of sounds),
 *   - at most one chime per burst (realtime events arrive in groups),
 *   - respect the user's mute choice.
 */

const SOUND_PREF_KEY = "sayvors.notif.sound";
const MIN_GAP_MS = 1500;

let audioContext: AudioContext | null = null;
let lastPlayedAt = 0;

function getContext(): AudioContext | null {
  if (typeof window === "undefined") return null;
  const Ctor =
    window.AudioContext ??
    (window as unknown as { webkitAudioContext?: typeof AudioContext })
      .webkitAudioContext;
  if (!Ctor) return null;
  audioContext ??= new Ctor();
  return audioContext;
}

/** Resume the context after a user gesture; safe to call repeatedly. */
export function unlockNotificationSound(): void {
  const ctx = getContext();
  if (ctx && ctx.state === "suspended") {
    void ctx.resume().catch(() => {});
  }
}

export function notificationSoundEnabled(): boolean {
  try {
    return window.localStorage.getItem(SOUND_PREF_KEY) !== "off";
  } catch {
    return true;
  }
}

export function setNotificationSoundEnabled(on: boolean): void {
  try {
    window.localStorage.setItem(SOUND_PREF_KEY, on ? "on" : "off");
  } catch {
    /* private mode */
  }
}

/** Play one soft two-note chime, subject to visibility/mute/debounce. */
export function playNotificationSound(): void {
  if (typeof document === "undefined" || document.visibilityState !== "visible") {
    return;
  }
  if (!notificationSoundEnabled()) return;
  const now = Date.now();
  if (now - lastPlayedAt < MIN_GAP_MS) return;
  lastPlayedAt = now;

  const ctx = getContext();
  if (!ctx) return;
  if (ctx.state === "suspended") void ctx.resume().catch(() => {});

  const start = ctx.currentTime;
  const notes = [
    { freq: 880, at: 0 },
    { freq: 1174.66, at: 0.12 },
  ];
  for (const { freq, at } of notes) {
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "sine";
    osc.frequency.value = freq;
    gain.gain.setValueAtTime(0.0001, start + at);
    gain.gain.exponentialRampToValueAtTime(0.08, start + at + 0.02);
    gain.gain.exponentialRampToValueAtTime(0.0001, start + at + 0.32);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start(start + at);
    osc.stop(start + at + 0.35);
  }
}
