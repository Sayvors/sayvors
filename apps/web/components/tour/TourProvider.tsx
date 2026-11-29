"use client";

import { driver, type Driver } from "driver.js";
import "driver.js/dist/driver.css";
import { usePathname, useRouter } from "next/navigation";
import Image from "next/image";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
} from "react";
import { GETTING_STARTED_TOUR, pageTourFor, type TourStep } from "@/lib/tour/steps";
import { closeNavDrawer, openNavDrawer, targetsNav } from "@/lib/tour/nav-drawer";

const STORAGE_KEY = "sayvors.tour";

function resolveTourElement(selector: string | null): Element | null {
  if (!selector) return null;
  if (selector !== "main") return document.querySelector(selector);
  const main = document.querySelector("main");
  if (!main) return null;

  // A page may declare its own spotlight target. Otherwise prefer a real
  // content card over the whole pane, a thin header strip, or a giant
  // page wrapper that merely holds every card.
  const explicit = main.querySelector('[data-tour="page-primary"]');
  if (explicit) return explicit;

  const maxHeight = Math.min(700, Math.max(240, window.innerHeight * 0.75));
  for (const group of ["section, article, .ui-card, form", "div"]) {
    for (const el of Array.from(main.querySelectorAll(group))) {
      const r = el.getBoundingClientRect();
      if (
        r.height >= 80 &&
        r.height <= maxHeight &&
        r.width <= main.clientWidth + 4
      ) {
        return el;
      }
    }
  }
  return main.firstElementChild ?? main;
}

type TourPhase = "idle" | "welcome" | "active";

interface TourContextValue {
  /** Start the getting-started tour from the first step. */
  startTour: () => void;
  /** Start the tour for the page currently on screen, if one exists. */
  startPageTour: () => void;
  /** Whether the current page has its own tour. */
  hasPageTour: boolean;
}

const TourContext = createContext<TourContextValue>({
  startTour: () => {},
  startPageTour: () => {},
  hasPageTour: false,
});

export function useTour() {
  return useContext(TourContext);
}

export default function TourProvider({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const [phase, setPhase] = useState<TourPhase>("idle");
  const driverRef = useRef<Driver | null>(null);
  const stepRef = useRef(0);
  const stepsRef = useRef<TourStep[]>(GETTING_STARTED_TOUR);
  const timersRef = useRef<number[]>([]);
  const pathnameRef = useRef(pathname);
  pathnameRef.current = pathname;
  // Mirror of showStep so the long-lived driver callbacks always reach the
  // latest closure (pathname changes across tour navigation).
  const showStepRef = useRef<(index: number) => void>(() => {});

  const later = useCallback((fn: () => void, ms: number) => {
    const id = window.setTimeout(fn, ms);
    timersRef.current.push(id);
  }, []);

  /** Awaitable delay, tracked so `clearTimers` can still cancel the tour. */
  const delay = useCallback(
    (ms: number) =>
      new Promise<void>((resolve) => {
        const id = window.setTimeout(resolve, ms);
        timersRef.current.push(id);
      }),
    []
  );

  /**
   * Wait for an element to be genuinely on-screen, not merely in the DOM.
   *
   * The nav drawer is off-screen on a phone, so `querySelector` finds it
   * immediately while driver.js spotlights nothing. Polling the bounding box
   * checks the thing that actually matters, and bounded so a genuinely missing
   * anchor falls through to the existing centred-popover fallback rather than
   * hanging the tour.
   */
  const waitForOnScreen = useCallback(
    async (selector: string | null, timeoutMs = 1500): Promise<Element | null> => {
      if (!selector) return null;
      const started = Date.now();
      for (;;) {
        const el = resolveTourElement(selector);
        if (el) {
          const r = el.getBoundingClientRect();
          if (r.width > 0 && r.left >= -1 && r.right <= window.innerWidth + 1) return el;
        }
        if (Date.now() - started > timeoutMs) return el;
        await delay(60);
      }
    },
    [delay]
  );

  const clearTimers = useCallback(() => {
    for (const id of timersRef.current) window.clearTimeout(id);
    timersRef.current = [];
  }, []);

  /** Wait (up to ~3s) for a cross-page element to appear after navigation. */
  const waitFor = useCallback(
    (selector: string | null): Promise<Element | null> =>
      new Promise((resolve) => {
        if (!selector) return resolve(null);
        const started = Date.now();
        const tick = () => {
          const el = resolveTourElement(selector);
          if (el) return resolve(el);
          if (Date.now() - started > 3000) return resolve(null);
          later(tick, 120);
        };
        tick();
      }),
    [later]
  );

  const persist = useCallback((state: "done" | "skipped") => {
    try {
      window.localStorage.setItem(STORAGE_KEY, state);
    } catch {
      /* private mode — tour just re-offers next visit */
    }
  }, []);

  const endTour = useCallback(
    (state: "done" | "skipped") => {
      clearTimers();
      stepRef.current = 0;
      try {
        if (driverRef.current?.isActive()) driverRef.current.destroy();
      } catch {
        /* already gone */
      }
      driverRef.current = null;
      // Exiting mid-tour must not leave the nav covering the page.
      closeNavDrawer();
      persist(state);
      setPhase("idle");
    },
    [clearTimers, persist]
  );

  const showStep = useCallback(
    (index: number) => {
      const steps = stepsRef.current;
      if (index >= steps.length) {
        endTour("done");
        return;
      }
      stepRef.current = index;
      const step = steps[index];
      const go = async () => {
        if (step.route !== pathnameRef.current) {
          router.push(step.route);
        }
        // A step that points into the nav needs the nav to be visible first.
        // On a phone it is an off-screen drawer, so driver.js would find the
        // element in the DOM and spotlight nothing — the popover would claim
        // "This is Connect" beside an empty screen.
        const navStep = targetsNav(step.selector);
        if (navStep) openNavDrawer();
        // Nav steps wait for the anchor to be genuinely on-screen, which means
        // after the drawer has finished sliding in. Everything else keeps the
        // original wait, so no step gets slower than it was.
        const el = navStep
          ? await waitForOnScreen(step.selector)
          : await waitFor(step.selector);
        if (!driverRef.current) {
          driverRef.current = driver({
            popoverClass: "sayvors-tour-popover",
            allowClose: false,
            nextBtnText: "Next",
            prevBtnText: "Skip & exit",
            showButtons: ["next", "previous"],
            disableActiveInteraction: false,
            onNextClick: () => {
              // Leaving a nav step: shut the drawer so it does not sit over
              // the next step's content.
              if (navStep) closeNavDrawer();
              if (stepRef.current + 1 >= stepsRef.current.length) endTour("done");
              else showStepRef.current(stepRef.current + 1);
            },
            onPrevClick: () => endTour("skipped"),
          });
        }
        driverRef.current.highlight({
          ...(el ? { element: el } : {}),
          popover: {
            title: `${index + 1}/${steps.length} · ${step.title}`,
            description: step.body,
            // NOTE: driver.js `highlight()` forces showButtons: [] — the
            // global config is ignored on this path, so repeat it here.
            showButtons: ["next", "previous"],
          },
        });
      };
      void go();
    },
    [router, waitFor, waitForOnScreen, endTour]
  );
  showStepRef.current = showStep;

  const startTourSteps = useCallback(
    (steps: TourStep[]) => {
      clearTimers();
      try {
        if (driverRef.current?.isActive()) driverRef.current.destroy();
      } catch {
        /* already gone */
      }
      driverRef.current = null;
      stepsRef.current = steps;
      setPhase("active");
      // Let the welcome modal unmount before spotlighting.
      later(() => showStepRef.current(0), 60);
    },
    [clearTimers, later],
  );

  const startTour = useCallback(
    () => startTourSteps(GETTING_STARTED_TOUR),
    [startTourSteps],
  );

  const pageTour = pageTourFor(pathname);
  const hasPageTour = Boolean(pageTour);

  const startPageTour = useCallback(() => {
    const steps = pageTourFor(pathnameRef.current);
    if (steps) startTourSteps(steps);
  }, [startTourSteps]);

  /* First visit: offer the tour once. Defer the state change to a tracked
     timer so the effect does not synchronously cascade a render. */
  useEffect(() => {
    let seen: string | null = null;
    try {
      seen = window.localStorage.getItem(STORAGE_KEY);
    } catch {
      /* private mode */
    }
    if (!seen) later(() => setPhase("welcome"), 0);
  }, [later]);

  useEffect(
    () => () => {
      clearTimers();
      try {
        driverRef.current?.destroy();
      } catch {
        /* already gone */
      }
      driverRef.current = null;
    },
    [clearTimers]
  );

  const skip = () => endTour("skipped");

  return (
    <TourContext.Provider value={{ startTour, startPageTour, hasPageTour }}>
      {children}

      {/* Welcome (first visit) */}
      {phase === "welcome" && (
        <div className="fixed inset-0 z-[90] flex items-center justify-center bg-ink/50 p-4" role="dialog" aria-modal="true" aria-label="Welcome to Sayvors">
          <div className="w-full max-w-sm rounded-[8px] border-2 border-white bg-white p-6 text-center shadow-[0_18px_50px_rgba(58,39,120,0.25)] dark:border-fog/[0.1] dark:bg-ink">
            <div className="flex items-center justify-center gap-2.5">
              <Image src="/Sayvors_Icon.png" alt="" width={40} height={40} className="h-10 w-auto" />
              <Image
                src="/Sayvors_Wordmark_Dark.png"
                alt="Sayvors"
                width={130}
                height={22}
                className="h-5 w-auto dark:hidden"
              />
              <Image
                src="/Sayvors_Wordmark_Light.png"
                alt="Sayvors"
                width={130}
                height={22}
                className="hidden h-5 w-auto dark:block"
              />
            </div>
            <h2 className="mt-3 text-[17px] font-bold text-ink dark:text-fog">Welcome to Sayvors 👋</h2>
            <p className="mt-1.5 text-[13px] leading-relaxed text-ink/55 dark:text-fog/55">
              Take a 1-minute tour: connect Google, create or verify a location,
              and see where AI replies wait for your approval.
            </p>
            <div className="mt-5 flex items-center justify-center gap-2">
              <button
                onClick={skip}
                className="rounded-[8px] px-4 py-2.5 text-[12.5px] font-semibold text-ink/50 outline-none transition hover:bg-ink/[0.04] hover:text-ink focus-visible:ring-2 focus-visible:ring-deep-violet/30 dark:text-fog/50 dark:hover:bg-fog/[0.06] dark:hover:text-fog"
              >
                Skip & exit
              </button>
              <button
                onClick={startTour}
                className="rounded-[8px] bg-deep-violet px-5 py-2.5 text-[12.5px] font-bold text-white shadow-sm shadow-deep-violet/25 outline-none transition hover:bg-deep-violet/90 focus-visible:ring-2 focus-visible:ring-deep-violet/40 active:scale-[0.98]"
              >
                Next
              </button>
            </div>
          </div>
        </div>
      )}
    </TourContext.Provider>
  );
}
