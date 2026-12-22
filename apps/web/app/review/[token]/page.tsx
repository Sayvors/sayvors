"use client";

import { useEffect, useRef, useState } from "react";
import type { FormEvent, KeyboardEvent } from "react";
import { useParams } from "next/navigation";
import { API_BASE } from "@/lib/api-base";
import "./review-landing.css";

type LandingData = {
  business_name: string;
  location: string | null;
  category: string | null;
  image_url: string | null;
  /** Present only when opened from a stable share link. */
  session_token?: string | null;
};

type Suggestion = { tag: string; text: string };

type RatingResult = {
  mode: "google" | "feedback";
  suggestions: Suggestion[];
  google_review_url: string | null;
};

type LoadState = "loading" | "ready" | "missing" | "error";

const FALLBACK_IMAGE = "/review-landing-fallback.svg";

const STATUS: Record<number, string> = {
  0: "No pressure, just honesty.",
  1: "We're sorry to hear that.",
  2: "Sorry it wasn't better.",
  3: "Thanks for the honest feedback.",
  4: "Glad you enjoyed it!",
  5: "Five stars — that made our day!",
};

const STAR_VALUES = [1, 2, 3, 4, 5] as const;

function StarIcon() {
  return (
    <svg viewBox="0 0 60 60" aria-hidden="true">
      <path d="M30 5c2.6 7.7 5 15.2 7.2 22.5 8.1.1 16.2.2 24.2.4-6.6 4.6-13.1 9.2-19.7 13.8 2.4 7.8 4.8 15.6 7.2 23.4-6.7-4.8-13.4-9.6-20.1-14.4-6.7 4.8-13.4 9.6-20.1 14.4 2.4-7.8 4.8-15.6 7.2-23.4-6.6-4.6-13.1-9.2-19.7-13.8 8-.2 16.1-.3 24.2-.4C24.4 20.2 26.8 12.7 29.4 5h.6z" />
    </svg>
  );
}

function GoogleGlyph() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <path fill="#4285F4" d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z" />
      <path fill="#34A853" d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z" />
      <path fill="#FBBC05" d="M5.84 14.1c-.22-.66-.35-1.36-.35-2.1s.13-1.44.35-2.1V7.06H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.94l3.66-2.84z" />
      <path fill="#EA4335" d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.06l3.66 2.84c.87-2.6 3.3-4.52 6.16-4.52z" />
    </svg>
  );
}

function ArrowRightIcon() {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M5 12h14M13 6l6 6-6 6" />
    </svg>
  );
}

function Doodles() {
  return (
    <>
      <div className="rl-doodle rl-doodle--stars rl-doodle--float" aria-hidden="true">
        <svg viewBox="0 0 120 110" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
          <path d="M42 12c4 11 8 22 12 33 13 .2 26 .4 39 .7-10.5 7.6-21 15.2-31.5 22.7 3.8 12.2 7.5 24.4 11.2 36.6-10.5-7.6-21-15.2-31.5-22.8-10.5 7.6-21 15.2-31.5 22.8 3.7-12.2 7.4-24.4 11.2-36.6C10.4 61.4 9.5 53.7 8 46c13-.3 26-.5 39-.7 3.7-11.1 7.4-22.2 11.1-33.3z" transform="translate(13 2) scale(.86)" className="rl-accent-fill" fillOpacity=".22" />
          <path d="M98 8l3 10 10 3-10 3-3 10-3-10-10-3 10-3z" className="rl-accent-fill" />
          <path d="M18 92c8 5 17 6 26 2M94 76c8-2 15-7 18-15" strokeWidth="2" />
          <circle cx="107" cy="41" r="2.5" fill="currentColor" stroke="none" />
          <circle cx="14" cy="58" r="2" fill="currentColor" stroke="none" />
        </svg>
      </div>

      <div className="rl-doodle rl-doodle--spiral rl-doodle--float-slow" aria-hidden="true">
        <svg viewBox="0 0 90 90" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round">
          <path d="M45 44c0-5-4-8-8-6-6 2-6 11 1 15 9 5 22-3 23-15 1-15-13-26-28-23C17 18 6 35 12 52c5 16 23 27 42 22" />
        </svg>
      </div>

      <div className="rl-doodle rl-doodle--cup rl-doodle--float-slow" aria-hidden="true">
        <svg viewBox="0 0 120 112" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
          <path d="M24 47h61v23c0 15-11 25-25 25H49c-14 0-25-10-25-25V47z" />
          <path d="M85 55c12-2 20 4 20 13 0 10-9 16-22 14" />
          <path d="M35 35c-5-8 7-11 2-20M53 35c-5-8 7-11 2-20M71 35c-5-8 7-11 2-20" />
          <path d="M32 96c12 4 28 4 42 0" />
          <path d="M95 17l3 8 8 3-8 3-3 8-3-8-8-3 8-3z" className="rl-accent-fill" />
        </svg>
      </div>

      <div className="rl-doodle rl-doodle--squiggle" aria-hidden="true">
        <svg viewBox="0 0 170 34" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round">
          <path d="M4 21c12-13 22 8 34-2s21 10 33 1 21 7 34-1 20 5 31-4" />
          <path d="M10 29c15-2 28 1 42-1s28 1 42-1" strokeWidth="1.6" opacity=".55" />
        </svg>
      </div>

      <div className="rl-doodle rl-doodle--spark" aria-hidden="true">
        <svg viewBox="0 0 54 54" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round">
          <path d="M27 4v13M27 37v13M4 27h13M37 27h13M11 11l9 9M34 34l9 9M43 11l-9 9M20 34l-9 9" />
          <circle cx="27" cy="27" r="4" className="rl-accent-fill" />
        </svg>
      </div>

      <div className="rl-doodle rl-doodle--dot" aria-hidden="true">
        <svg viewBox="0 0 70 70" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round">
          <circle cx="35" cy="35" r="26" strokeDasharray="2 9" className="rl-accent-fill" />
          <path d="M23 37c8 5 17 5 25-1" strokeWidth="2" />
        </svg>
      </div>

      <div className="rl-doodle rl-doodle--heart" aria-hidden="true">
        <svg viewBox="0 0 60 56" fill="none" stroke="currentColor" strokeWidth="2.3" strokeLinecap="round" strokeLinejoin="round">
          <path d="M30 49C17 39 8 31 8 20c0-8 6-13 13-13 5 0 8 3 9 7 2-4 5-7 10-7 8 0 13 6 13 13 0 11-9 19-23 29z" />
        </svg>
      </div>
    </>
  );
}

function SideNotes() {
  return (
    <>
      <aside className="rl-side-note rl-side-note--left" aria-hidden="true">
        <p>Thanks for stopping by!</p>
        <span>a little note from your friends</span>
        <svg className="rl-arrow" viewBox="0 0 86 66" fill="none" stroke="currentColor" strokeWidth="2.3" strokeLinecap="round" strokeLinejoin="round">
          <path d="M7 8c18 3 34 13 46 28 5 6 9 12 12 19" />
          <path d="M47 49l18 8-6-19" />
          <path d="M61 9l3 8 8 3-8 3-3 8-3-8-8-3 8-3z" className="rl-accent-fill" stroke="none" />
        </svg>
      </aside>

      <aside className="rl-side-note rl-side-note--right" aria-hidden="true">
        <svg className="rl-badge-star" viewBox="0 0 60 60" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinejoin="round">
          <path d="M30 5c2.6 7.7 5 15.2 7.2 22.5 8.1.1 16.2.2 24.2.4-6.6 4.6-13.1 9.2-19.7 13.8 2.4 7.8 4.8 15.6 7.2 23.4-6.7-4.8-13.4-9.6-20.1-14.4-6.7 4.8-13.4 9.6-20.1 14.4 2.4-7.8 4.8-15.6 7.2-23.4-6.6-4.6-13.1-9.2-19.7-13.8 8-.2 16.1-.3 24.2-.4C24.4 20.2 26.8 12.7 29.4 5h.6z" fill="currentColor" stroke="currentColor" />
        </svg>
        <p>Good cups.<br />Good company.</p>
        <span>Olaya, Riyadh</span>
      </aside>
    </>
  );
}

function Stamp({ rating }: { rating: number }) {
  if (rating >= 3) {
    return (
      <div className="rl-stamp" aria-hidden="true">
        <div>
          <strong>{rating}/5</strong>
          <span>thank you</span>
        </div>
      </div>
    );
  }
  return (
    <div className="rl-stamp" aria-hidden="true">
      <div>
        <svg className="rl-stamp-heart" viewBox="0 0 60 56" fill="none" stroke="currentColor" strokeWidth="4" strokeLinecap="round" strokeLinejoin="round">
          <path d="M30 49C17 39 8 31 8 20c0-8 6-13 13-13 5 0 8 3 9 7 2-4 5-7 10-7 8 0 13 6 13 13 0 11-9 19-23 29z" />
        </svg>
        <span>listening</span>
      </div>
    </div>
  );
}

function CopyIcon() {
  return (
    <svg viewBox="0 0 28 28" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round">
      <rect x="9" y="8" width="13" height="15" rx="4" />
      <path d="M6 18V7a3 3 0 0 1 3-3h8" />
    </svg>
  );
}

function PoweredBy() {
  return (
    <span className="rl-powered">
      Powered by <strong>Sayvors</strong>
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" aria-hidden="true">
        <path d="M12 2.8c1.1 3.2 2.1 6.2 3 9.2 3.3 0 6.6.1 9.9.2-2.7 1.9-5.4 3.8-8.1 5.7 1 3.2 2 6.4 3 9.6-2.8-2-5.5-4-8.2-5.9-2.8 2-5.5 4-8.2 5.9 1-3.2 2-6.4 3-9.6-2.7-1.9-5.4-3.8-8.1-5.7 3.3-.1 6.6-.2 9.9-.2.9-3 1.9-6 3-9.2z" fill="currentColor" stroke="currentColor" />
      </svg>
    </span>
  );
}

async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // Fall through to the legacy selection path.
  }
  try {
    const el = document.createElement("textarea");
    el.value = text;
    el.setAttribute("readonly", "");
    el.style.position = "fixed";
    el.style.opacity = "0";
    document.body.appendChild(el);
    el.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(el);
    return ok;
  } catch {
    return false;
  }
}

async function responseError(res: Response, fallback: string): Promise<string> {
  // 5xx bodies are internal/provider text; never surface them to a customer.
  if (res.status >= 500) return fallback;
  try {
    const body = (await res.json()) as { detail?: unknown };
    if (typeof body.detail === "string" && body.detail.trim()) {
      return body.detail;
    }
  } catch {
    // Non-JSON error body.
  }
  return fallback;
}

export default function PublicReviewLandingPage() {
  const params = useParams<{ token: string }>();
  const token = typeof params?.token === "string" ? params.token : "";

  const [state, setState] = useState<LoadState>("loading");
  const [reloadKey, setReloadKey] = useState(0);
  const [data, setData] = useState<LandingData | null>(null);
  // A share link opens many visitors from one URL, so the API mints a
  // per-visitor token for writes. Normal request links use their URL token.
  const [sessionToken, setSessionToken] = useState<string | null>(null);
  const activeToken = sessionToken ?? token;
  const [imageFailed, setImageFailed] = useState(false);

  const [rating, setRating] = useState(0);
  const [ratingBusy, setRatingBusy] = useState(false);
  const [ratingError, setRatingError] = useState<string | null>(null);
  const [result, setResult] = useState<RatingResult | null>(null);

  const [selectedSuggestion, setSelectedSuggestion] = useState<number | null>(null);
  const [visitorName, setVisitorName] = useState("");
  const [feedbackText, setFeedbackText] = useState("");
  const [feedbackError, setFeedbackError] = useState<string | null>(null);
  const [feedbackBusy, setFeedbackBusy] = useState(false);
  const [feedbackDone, setFeedbackDone] = useState(false);

  const [toast, setToast] = useState<string | null>(null);
  const toastTimer = useRef<number | null>(null);
  const starRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const successHeadingRef = useRef<HTMLHeadingElement | null>(null);

  useEffect(() => {
    let cancelled = false;
    const controller = new AbortController();
    setState("loading");
    setData(null);
    setSessionToken(null);
    setVisitorName("");
    setImageFailed(false);
    setRating(0);
    setRatingBusy(false);
    setRatingError(null);
    setResult(null);
    setSelectedSuggestion(null);
    setFeedbackText("");
    setFeedbackError(null);
    setFeedbackBusy(false);
    setFeedbackDone(false);
    setToast(null);

    async function loadLanding() {
      if (!token) {
        setState("missing");
        return;
      }
      try {
        const res = await fetch(
          `${API_BASE}/api/v1/review-landing/${encodeURIComponent(token)}`,
          { signal: controller.signal, cache: "no-store" },
        );
        if (res.status === 404) {
          if (!cancelled) setState("missing");
          return;
        }
        if (!res.ok) throw new Error(String(res.status));
        const body = (await res.json()) as LandingData;
        if (!cancelled) {
          setData(body);
          setSessionToken(body.session_token ?? null);
          setState("ready");
        }
      } catch {
        if (!cancelled && !controller.signal.aborted) setState("error");
      }
    }

    void loadLanding();
    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [token, reloadKey]);

  useEffect(() => {
    if (state === "ready" && data) {
      document.title = `${data.business_name} · How was your visit?`;
    } else if (state === "missing") {
      document.title = "Review link unavailable · Sayvors";
    } else if (state === "error") {
      document.title = "Review page unavailable · Sayvors";
    }
  }, [state, data]);

  useEffect(() => {
    if (feedbackDone) {
      successHeadingRef.current?.focus({ preventScroll: true });
    }
  }, [feedbackDone]);

  useEffect(() => {
    return () => {
      if (toastTimer.current !== null) window.clearTimeout(toastTimer.current);
    };
  }, []);

  function hideToast() {
    if (toastTimer.current !== null) {
      window.clearTimeout(toastTimer.current);
      toastTimer.current = null;
    }
    setToast(null);
  }

  function showToast(message: string) {
    if (toastTimer.current !== null) window.clearTimeout(toastTimer.current);
    setToast(message);
    toastTimer.current = window.setTimeout(() => {
      setToast(null);
      toastTimer.current = null;
    }, 2600);
  }

  function resetRating() {
    hideToast();
    setRating(0);
    setRatingBusy(false);
    setRatingError(null);
    setResult(null);
    setSelectedSuggestion(null);
    setFeedbackText("");
    setFeedbackError(null);
    setFeedbackBusy(false);
    setFeedbackDone(false);
    starRefs.current[0]?.focus({ preventScroll: true });
  }

  async function selectRating(value: number) {
    if (ratingBusy) return;
    hideToast();
    setRating(value);
    setRatingBusy(true);
    setRatingError(null);
    setResult(null);
    setSelectedSuggestion(null);
    setFeedbackText("");
    setFeedbackError(null);
    setFeedbackDone(false);
    setFeedbackBusy(false);
    try {
      const res = await fetch(
        `${API_BASE}/api/v1/review-landing/${encodeURIComponent(activeToken)}/rating`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            rating: value,
            name: visitorName.trim() || undefined,
          }),
        },
      );
      if (!res.ok) throw new Error(String(res.status));
      const body = (await res.json()) as RatingResult;
      setResult(body);
    } catch {
      setRatingError("Couldn't save your rating. Please try again.");
    } finally {
      setRatingBusy(false);
    }
  }

  function handleStarKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const { key } = event;
    if (
      key !== "ArrowLeft" &&
      key !== "ArrowRight" &&
      key !== "Home" &&
      key !== "End"
    ) {
      return;
    }
    event.preventDefault();
    if (ratingBusy) return;
    let currentIndex = starRefs.current.findIndex(
      (el) => el === document.activeElement,
    );
    if (currentIndex < 0) currentIndex = rating > 0 ? rating - 1 : 0;
    let nextIndex = currentIndex;
    if (key === "ArrowRight") nextIndex = (currentIndex + 1) % STAR_VALUES.length;
    if (key === "ArrowLeft") {
      nextIndex = (currentIndex - 1 + STAR_VALUES.length) % STAR_VALUES.length;
    }
    if (key === "Home") nextIndex = 0;
    if (key === "End") nextIndex = STAR_VALUES.length - 1;
    const next = starRefs.current[nextIndex];
    next?.focus();
    void selectRating(STAR_VALUES[nextIndex]);
  }

  async function handleSuggestionClick(index: number) {
    if (!result) return;
    const item = result.suggestions[index];
    if (!item) return;
    setSelectedSuggestion(index);
    const copied = await copyText(item.text);
    showToast(
      copied
        ? "Copied — paste it into your Google review."
        : "Select the suggestion line and copy it into your review.",
    );
  }

  async function handleFeedbackSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!result || feedbackBusy) return;
    const message = feedbackText.trim();
    if (message.length < 4) {
      setFeedbackError("Add a few words so the team knows what happened.");
      textareaRef.current?.focus();
      return;
    }
    setFeedbackError(null);
    setFeedbackBusy(true);
    try {
      const res = await fetch(
        `${API_BASE}/api/v1/review-landing/${encodeURIComponent(activeToken)}/feedback`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            rating,
            message,
            name: visitorName.trim() || undefined,
          }),
        },
      );
      if (!res.ok) {
        const messageText = await responseError(
          res,
          "Couldn't send your feedback. Please try again.",
        );
        throw new Error(messageText);
      }
      setFeedbackDone(true);
    } catch (error) {
      setFeedbackError(
        error instanceof Error && error.message
          ? error.message
          : "Couldn't send your feedback. Please try again.",
      );
    } finally {
      setFeedbackBusy(false);
    }
  }

  const statusText = ratingBusy
    ? "Saving…"
    : ratingError ?? STATUS[rating] ?? STATUS[0];
  const coverSrc =
    data?.image_url && !imageFailed ? data.image_url : FALLBACK_IMAGE;
  const locationParts = [data?.location, data?.category].filter(Boolean);

  return (
    <div className="rl-root">
      <Doodles />
      <SideNotes />

      <main className="rl-page">
        {state === "loading" ? (
          <section
            className="rl-review-card rl-skeleton-wrap"
            aria-busy="true"
            aria-label="Loading review page"
          >
            <span className="rl-tape rl-tape--left" aria-hidden="true" />
            <span className="rl-tape rl-tape--right" aria-hidden="true" />
            <div className="rl-cover">
              <div className="rl-skeleton-block rl-skeleton-cover" />
            </div>
            <div className="rl-card-body">
              <div className="rl-skeleton-block rl-skeleton-line rl-w-40" />
              <div className="rl-skeleton-block rl-skeleton-line rl-w-65" />
              <div className="rl-skeleton-stars">
                {STAR_VALUES.map((value) => (
                  <div
                    key={value}
                    className="rl-skeleton-block rl-skeleton-star"
                  />
                ))}
              </div>
              <div className="rl-skeleton-block rl-skeleton-line rl-w-30" />
            </div>
          </section>
        ) : state === "missing" ? (
          <section className="rl-review-card" aria-labelledby="rev-missing-title">
            <div className="rl-status-card">
              <div className="rl-status-icon" aria-hidden="true">
                <svg viewBox="0 0 76 76" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
                  <circle cx="38" cy="38" r="30" strokeDasharray="4 7" />
                  <path d="M30 30c0-5 4-8 8-8s8 3 8 8c0 7-8 7-8 15" />
                  <circle cx="38" cy="54" r="2.2" fill="currentColor" stroke="none" />
                </svg>
              </div>
              <h1 id="rev-missing-title">This review link isn&apos;t available</h1>
              <p>
                It may have expired or been replaced. Ask the business for a
                fresh link.
              </p>
            </div>
          </section>
        ) : state === "error" || !data ? (
          <section className="rl-review-card" aria-labelledby="rev-error-title">
            <div className="rl-status-card">
              <div className="rl-status-icon" aria-hidden="true">
                <svg viewBox="0 0 76 76" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M22 32h30v22c0 8-6 13-15 13s-15-5-15-13V32z" />
                  <path d="M52 39c8-1 13 3 13 8s-6 9-15 8" />
                  <path d="M31 24c-3-5 4-7 1-12M42 24c-3-5 4-7 1-12" />
                </svg>
              </div>
              <h1 id="rev-error-title">Couldn&apos;t load this page</h1>
              <p>Check your connection and try again.</p>
              <button
                type="button"
                className="rl-btn rl-btn-primary"
                onClick={() => setReloadKey((key) => key + 1)}
              >
                Try again
              </button>
            </div>
          </section>
        ) : (
          <section className="rl-review-card" aria-labelledby="business-name">
            <span className="rl-tape rl-tape--left" aria-hidden="true" />
            <span className="rl-tape rl-tape--right" aria-hidden="true" />

            <div className="rl-cover">
              {/* Plain img: location media URLs are provider/CDN URLs, not
                  registered Next image hosts; fallback keeps the card pretty. */}
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src={coverSrc}
                alt={
                  data.image_url && !imageFailed
                    ? `${data.business_name} location photo`
                    : `${data.business_name} illustrated storefront`
                }
                width={860}
                height={344}
                onError={() => setImageFailed(true)}
              />
              <span className="rl-cover-sticker" aria-hidden="true">
                <svg viewBox="0 0 60 60" fill="none" stroke="currentColor" strokeWidth="2.3" strokeLinejoin="round">
                  <path d="M30 5c2.6 7.7 5 15.2 7.2 22.5 8.1.1 16.2.2 24.2.4-6.6 4.6-13.1 9.2-19.7 13.8 2.4 7.8 4.8 15.6 7.2 23.4-6.7-4.8-13.4-9.6-20.1-14.4-6.7 4.8-13.4 9.6-20.1 14.4 2.4-7.8 4.8-15.6 7.2-23.4-6.6-4.6-13.1-9.2-19.7-13.8 8-.2 16.1-.3 24.2-.4C24.4 20.2 26.8 12.7 29.4 5h.6z" fill="currentColor" stroke="currentColor" />
                </svg>
              </span>
            </div>

            <div className="rl-card-body">
              <header className="rl-biz">
                <p className="rl-eyebrow">A little note from</p>
                <h1 id="business-name">{data.business_name}</h1>
                {locationParts.length > 0 ? (
                  <p className="rl-location">
                    <svg className="rl-map-pin" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                      <path d="M12 21s7-6.1 7-11.4A7 7 0 0 0 5 9.6C5 14.9 12 21 12 21z" />
                      <circle cx="12" cy="9.5" r="2.4" />
                    </svg>
                    {data.location ? <span>{data.location}</span> : null}
                    {data.location && data.category ? (
                      <span className="rl-sep" aria-hidden="true">·</span>
                    ) : null}
                    {data.category ? (
                      <span className="rl-category">{data.category}</span>
                    ) : null}
                  </p>
                ) : null}
                {data.session_token ? (
                  <label className="rl-name-field">
                    <span>Your name (optional)</span>
                    <input
                      type="text"
                      value={visitorName}
                      onChange={(event) => setVisitorName(event.target.value)}
                      maxLength={120}
                      autoComplete="name"
                      placeholder="e.g. Sara"
                    />
                  </label>
                ) : null}
              </header>

              <div className="rl-doodle-rule" aria-hidden="true">
                <svg viewBox="0 0 168 14" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round">
                  <path d="M3 8c14-7 25 5 39-1s24 6 38 0 24 6 38 0 24 5 47-2" className="rl-accent-fill" stroke="var(--accent)" />
                  <circle cx="150" cy="4" r="2.2" fill="currentColor" stroke="none" />
                </svg>
              </div>

              <section className="rl-rating-block" aria-labelledby="rating-prompt">
                <h2 id="rating-prompt">How was your visit?</h2>
                <p className="rl-rating-hint">Tap a star — it takes ten seconds.</p>

                <div
                  className="rl-stars"
                  role="radiogroup"
                  aria-labelledby="rating-prompt"
                  onKeyDown={handleStarKeyDown}
                >
                  {STAR_VALUES.map((value) => {
                    const lit = rating > 0 && value <= rating;
                    const exact = value === rating;
                    const tabIndex =
                      rating === 0 ? (value === 1 ? 0 : -1) : exact ? 0 : -1;
                    return (
                      <button
                        key={value}
                        ref={(el) => {
                          starRefs.current[value - 1] = el;
                        }}
                        className={`rl-star${lit ? " rl-is-lit" : ""}${exact ? " rl-is-selected" : ""}`}
                        type="button"
                        role="radio"
                        aria-checked={exact}
                        aria-label={`${value} star${value === 1 ? "" : "s"}`}
                        tabIndex={tabIndex}
                        disabled={ratingBusy}
                        style={{
                          animationDelay: lit
                            ? `${(value - 1) * 45}ms`
                            : undefined,
                        }}
                        onClick={() => void selectRating(value)}
                      >
                        <StarIcon />
                      </button>
                    );
                  })}
                </div>

                <p
                  className={`rl-rating-status${ratingError ? " rl-status-error" : ""}`}
                  role="status"
                  aria-live="polite"
                >
                  {statusText}
                </p>
              </section>

              <section className="rl-panel" aria-live="polite" hidden={!result}>
                {result?.mode === "google" ? (
                  <>
                    <div className="rl-panel-head">
                      <div>
                        <h3>
                          {rating === 5
                            ? "Five stars! That made our day."
                            : rating === 4
                              ? "Four stars — glad you enjoyed it."
                              : "Good visit? Help others find us."}
                        </h3>
                        <p>
                          {result.suggestions.length > 0
                            ? "Pick a starter line to copy, edit it if you like, then continue to Google."
                            : "Your review helps neighbours find us."}
                        </p>
                      </div>
                      <Stamp rating={rating} />
                    </div>

                    {result.suggestions.length > 0 ? (
                      <div className="rl-suggestions">
                        {result.suggestions.map((item, index) => {
                          const selected = selectedSuggestion === index;
                          return (
                            <button
                              key={`${item.tag}-${index}`}
                              className="rl-suggestion"
                              type="button"
                              aria-pressed={selected}
                              onClick={() => void handleSuggestionClick(index)}
                            >
                              <span className="rl-suggestion-tag">{item.tag}</span>
                              <span className="rl-suggestion-text">{item.text}</span>
                              <span className="rl-suggestion-copy" aria-hidden="true">
                                <CopyIcon />
                              </span>
                            </button>
                          );
                        })}
                      </div>
                    ) : null}

                    <div className="rl-btn-row">
                      {result.google_review_url ? (
                        <a
                          className="rl-btn rl-btn-primary rl-btn-google"
                          href={`${API_BASE}/api/v1/review-landing/${encodeURIComponent(activeToken)}/google`}
                          target="_blank"
                          rel="noopener noreferrer"
                        >
                          <span className="rl-google-mark" aria-hidden="true">
                            <GoogleGlyph />
                          </span>
                          Continue to Google
                          <ArrowRightIcon />
                        </a>
                      ) : null}
                    </div>
                    <p className="rl-micro-copy">
                      {result.suggestions.length > 0
                        ? "Copied lines are ready to paste into your review."
                        : "Opens the official Google review page."}
                    </p>
                    <button
                      className="rl-link-btn"
                      type="button"
                      onClick={resetRating}
                    >
                      Choose another rating
                    </button>
                  </>
                ) : null}

                {result?.mode === "feedback" && feedbackDone ? (
                  <div className="rl-success">
                    <div className="rl-success-mark" aria-hidden="true">
                      <svg viewBox="0 0 74 74" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
                        <circle cx="37" cy="37" r="30" strokeDasharray="4 7" className="rl-accent-fill" />
                        <path d="M22 38l10 10 21-23" />
                      </svg>
                    </div>
                    <h3 ref={successHeadingRef} tabIndex={-1}>
                      Thank you for being honest.
                    </h3>
                    <p>
                      Your note is with {data.business_name}. If they need more
                      detail, they&apos;ll reach out.
                    </p>
                    <button
                      className="rl-link-btn"
                      type="button"
                      onClick={resetRating}
                    >
                      Choose another rating
                    </button>
                  </div>
                ) : null}

                {result?.mode === "feedback" && !feedbackDone ? (
                  <>
                    <div className="rl-panel-head">
                      <div>
                        <h3>
                          {rating === 1
                            ? "That's not the visit we wanted."
                            : "Sorry it wasn't better."}
                        </h3>
                        <p>
                          Tell us what happened. Your note goes privately to the{" "}
                          {data.business_name} team — not publicly.
                        </p>
                      </div>
                      <Stamp rating={rating} />
                    </div>

                    <form className="rl-feedback-form" onSubmit={handleFeedbackSubmit} noValidate>
                      <div className="rl-field">
                        <label htmlFor="rl-feedback-text">
                          What could we do better?
                        </label>
                        <textarea
                          ref={textareaRef}
                          id="rl-feedback-text"
                          name="feedback"
                          rows={4}
                          value={feedbackText}
                          onChange={(event) => {
                            setFeedbackText(event.target.value);
                            if (feedbackError && event.target.value.trim().length >= 4) {
                              setFeedbackError(null);
                            }
                          }}
                          placeholder="The coffee, the wait, the space — tell us what missed the mark."
                          aria-invalid={feedbackError ? "true" : "false"}
                          aria-describedby={feedbackError ? "rl-feedback-error" : undefined}
                          disabled={feedbackBusy}
                        />
                        {feedbackError ? (
                          <p className="rl-field-error" id="rl-feedback-error" role="alert">
                            {feedbackError}
                          </p>
                        ) : null}
                      </div>
                      <button
                        className="rl-btn rl-btn-primary"
                        type="submit"
                        disabled={feedbackBusy}
                        aria-busy={feedbackBusy}
                      >
                        {feedbackBusy ? "Sending…" : "Send private feedback"}
                        {!feedbackBusy ? <ArrowRightIcon /> : null}
                      </button>
                    </form>
                    <button
                      className="rl-link-btn"
                      type="button"
                      onClick={resetRating}
                    >
                      Choose another rating
                    </button>
                  </>
                ) : null}
              </section>

              <footer className="rl-card-foot">
                <span>Your feedback goes straight to {data.business_name}.</span>
                <PoweredBy />
              </footer>
            </div>
          </section>
        )}
      </main>

      <div
        className={`rl-toast${toast ? " rl-is-visible" : ""}`}
        role="status"
        aria-live="polite"
      >
        {toast}
      </div>
    </div>
  );
}
