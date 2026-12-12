"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { useI18n } from "@/lib/i18n/I18nProvider";

/**
 * Video with a real control frame: play/pause, a seekable progress bar with
 * elapsed/total time, mute and a volume slider plus -/+ steps.
 *
 * The native `controls` attribute cannot be styled or tested and renders
 * differently per browser, so the element runs control-less and this frame
 * owns the controls (all real buttons/inputs: keyboard works for free).
 * A refused playback (autoplay policy, dead CDN link) surfaces as an honest
 * error with a link out instead of a silent black box.
 */

const COPY = {
  en: {
    play: "Play",
    pause: "Pause",
    mute: "Mute",
    unmute: "Unmute",
    seek: "Seek",
    volume: "Volume",
    volumeUp: "Increase volume",
    volumeDown: "Decrease volume",
    error: "This video could not be played. Open it on Facebook instead.",
  },
  ar: {
    play: "تشغيل",
    pause: "إيقاف مؤقت",
    mute: "كتم",
    unmute: "إلغاء الكتم",
    seek: "التقدّم",
    volume: "مستوى الصوت",
    volumeUp: "رفع الصوت",
    volumeDown: "خفض الصوت",
    error: "تعذّر تشغيل هذا الفيديو. افتحه على Facebook.",
  },
} as const;

function fmtTime(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return "0:00";
  const m = Math.floor(seconds / 60);
  const s = Math.floor(seconds % 60);
  return `${m}:${String(s).padStart(2, "0")}`;
}

const ICON = "h-4 w-4";

function PlayIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="currentColor" className={ICON} aria-hidden>
      <path d="M8 5.5v13l11-6.5-11-6.5z" />
    </svg>
  );
}

function PauseIcon() {
  return (
    <svg viewBox="0 0 24 24" fill="currentColor" className={ICON} aria-hidden>
      <rect x="6.5" y="5" width="4" height="14" rx="1" />
      <rect x="13.5" y="5" width="4" height="14" rx="1" />
    </svg>
  );
}

function SpeakerIcon({ muted }: { muted: boolean }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" className={ICON} aria-hidden>
      <path d="M4 9.5h3.5L12 5.5v13l-4.5-4H4v-5z" fill="currentColor" stroke="none" />
      {muted ? (
        <path d="M16 9.5l4 5M20 9.5l-4 5" />
      ) : (
        <>
          <path d="M15.5 9a4 4 0 010 6" />
          <path d="M18 6.5a7.5 7.5 0 010 11" />
        </>
      )}
    </svg>
  );
}

export default function VideoPlayer({
  src,
  poster,
  className = "",
}: {
  src: string;
  poster?: string | null;
  className?: string;
}) {
  const { locale } = useI18n();
  const copy = COPY[locale === "ar" ? "ar" : "en"];
  const videoRef = useRef<HTMLVideoElement>(null);
  const [playing, setPlaying] = useState(false);
  const [duration, setDuration] = useState(0);
  const [current, setCurrent] = useState(0);
  const [volume, setVolume] = useState(1);
  const [muted, setMuted] = useState(false);
  const [waiting, setWaiting] = useState(false);
  const [error, setError] = useState(false);

  useEffect(() => {
    const v = videoRef.current;
    if (!v) return;
    const onTime = () => setCurrent(v.currentTime);
    const onMeta = () => setDuration(Number.isFinite(v.duration) ? v.duration : 0);
    const onPlay = () => setPlaying(true);
    const onPause = () => setPlaying(false);
    const onVolume = () => {
      setVolume(v.volume);
      setMuted(v.muted || v.volume === 0);
    };
    const onWait = () => setWaiting(true);
    const onReady = () => setWaiting(false);
    const onError = () => setError(true);
    v.addEventListener("timeupdate", onTime);
    v.addEventListener("loadedmetadata", onMeta);
    v.addEventListener("play", onPlay);
    v.addEventListener("pause", onPause);
    v.addEventListener("volumechange", onVolume);
    v.addEventListener("waiting", onWait);
    v.addEventListener("playing", onReady);
    v.addEventListener("canplay", onReady);
    v.addEventListener("error", onError);
    return () => {
      v.removeEventListener("timeupdate", onTime);
      v.removeEventListener("loadedmetadata", onMeta);
      v.removeEventListener("play", onPlay);
      v.removeEventListener("pause", onPause);
      v.removeEventListener("volumechange", onVolume);
      v.removeEventListener("waiting", onWait);
      v.removeEventListener("playing", onReady);
      v.removeEventListener("canplay", onReady);
      v.removeEventListener("error", onError);
    };
  }, []);

  const toggle = useCallback(() => {
    const v = videoRef.current;
    if (!v) return;
    if (v.paused) {
      // Browsers may refuse (autoplay policy): say so, never fake a play.
      void v.play().catch(() => setError(true));
    } else {
      v.pause();
    }
  }, []);

  const seek = (value: number) => {
    const v = videoRef.current;
    if (!v) return;
    v.currentTime = value;
    setCurrent(value);
  };

  const applyVolume = (next: number) => {
    const v = videoRef.current;
    const clamped = Math.max(0, Math.min(1, next));
    setVolume(clamped);
    setMuted(clamped === 0);
    if (v) {
      v.volume = clamped;
      v.muted = clamped === 0;
    }
  };

  const toggleMute = () => {
    const v = videoRef.current;
    const next = !(muted || volume === 0);
    setMuted(next);
    if (v) v.muted = next;
  };

  const button =
    "flex h-8 w-8 items-center justify-center rounded-[8px] text-white transition hover:bg-white/15 focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-white disabled:opacity-40";

  return (
    <div className={`overflow-hidden rounded-[8px] border border-[var(--ui-line)] bg-black ${className}`}>
      <div className="relative">
        <video
          ref={videoRef}
          src={src}
          poster={poster ?? undefined}
          preload="metadata"
          playsInline
          className="block max-h-[60vh] w-full bg-black object-contain"
          onClick={toggle}
        />
        {!playing && !error && (
          <button
            type="button"
            onClick={toggle}
            aria-label={copy.play}
            className="absolute inset-0 m-auto flex h-14 w-14 items-center justify-center rounded-full bg-black/70 text-white transition hover:bg-black focus-visible:outline focus-visible:outline-[3px] focus-visible:outline-white"
          >
            <svg viewBox="0 0 24 24" fill="currentColor" className="h-7 w-7" aria-hidden>
              <path d="M8 5.5v13l11-6.5-11-6.5z" />
            </svg>
          </button>
        )}
        {waiting && !error && (
          <span
            aria-hidden
            className="absolute inset-0 m-auto h-8 w-8 animate-spin rounded-full border-2 border-white/30 border-t-white"
          />
        )}
        {error && (
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 bg-black px-4 text-center">
            <p className="text-[12.5px] font-semibold text-white/80">{copy.error}</p>
            <a
              href={src}
              target="_blank"
              rel="noopener noreferrer"
              className="text-[12px] font-semibold text-white underline underline-offset-2"
            >
              {src.slice(0, 48)}…
            </a>
          </div>
        )}
      </div>

      {!error && (
        <div className="flex items-center gap-2 bg-black px-2 py-1.5">
          <button type="button" onClick={toggle} aria-label={playing ? copy.pause : copy.play} className={button}>
            {playing ? <PauseIcon /> : <PlayIcon />}
          </button>
          <span className="w-[34px] shrink-0 text-end text-[10.5px] tabular-nums text-white/80">
            {fmtTime(current)}
          </span>
          <input
            type="range"
            min={0}
            max={duration || 0}
            step={0.1}
            value={Math.min(current, duration || 0)}
            onChange={(e) => seek(Number(e.target.value))}
            aria-label={copy.seek}
            className="h-1 min-w-0 flex-1 cursor-pointer accent-white"
          />
          <span className="w-[34px] shrink-0 text-[10.5px] tabular-nums text-white/80">
            {fmtTime(duration)}
          </span>
          <button type="button" onClick={toggleMute} aria-label={muted ? copy.unmute : copy.mute} className={button}>
            <SpeakerIcon muted={muted || volume === 0} />
          </button>
          <button
            type="button"
            onClick={() => applyVolume(volume - 0.1)}
            aria-label={copy.volumeDown}
            className={button}
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" className="h-3.5 w-3.5" aria-hidden>
              <path d="M5 12h14" strokeLinecap="round" />
            </svg>
          </button>
          <input
            type="range"
            min={0}
            max={1}
            step={0.05}
            value={muted ? 0 : volume}
            onChange={(e) => applyVolume(Number(e.target.value))}
            aria-label={copy.volume}
            className="hidden h-1 w-16 cursor-pointer accent-white sm:block"
          />
          <button
            type="button"
            onClick={() => applyVolume(volume + 0.1)}
            aria-label={copy.volumeUp}
            className={button}
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" className="h-3.5 w-3.5" aria-hidden>
              <path d="M12 5v14M5 12h14" strokeLinecap="round" />
            </svg>
          </button>
        </div>
      )}
    </div>
  );
}
