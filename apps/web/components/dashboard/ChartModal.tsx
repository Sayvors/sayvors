"use client";

import { useEffect, useRef } from "react";
import { createPortal } from "react-dom";

/** Focused, accessible view of one dashboard chart. */
export default function ChartModal({
  title,
  description,
  closeLabel,
  onClose,
  children,
}: {
  title: string;
  description: string;
  closeLabel: string;
  onClose: () => void;
  children: React.ReactNode;
}) {
  const panelRef = useRef<HTMLDivElement>(null);
  const closeRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    closeRef.current?.focus();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onClose();
        return;
      }
      if (event.key !== "Tab" || !panelRef.current) return;
      const focusable = Array.from(
        panelRef.current.querySelectorAll<HTMLElement>(
          'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])',
        ),
      ).filter((element) => !element.hasAttribute("disabled"));
      if (focusable.length === 0) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      previous?.focus();
    };
  }, [onClose]);

  if (typeof document === "undefined") return null;

  return createPortal(
    <div
      className="fixed inset-0 z-[120] flex items-center justify-center bg-ink/60 p-4"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="chart-modal-title"
        aria-describedby="chart-modal-description"
        className="max-h-[90vh] w-full max-w-3xl overflow-y-auto rounded-[8px] border border-ink/10 bg-white p-5 shadow-[0_24px_60px_-30px_rgba(20,16,31,0.45)] dark:border-fog/10 dark:bg-[#1d1636]"
      >
        <div className="flex items-start justify-between gap-4">
          <div>
            <h2
              id="chart-modal-title"
              className="text-[18px] font-bold text-ink dark:text-fog"
            >
              {title}
            </h2>
            <p
              id="chart-modal-description"
              className="mt-1 max-w-2xl text-[12px] leading-relaxed text-ink/55 dark:text-fog/55"
            >
              {description}
            </p>
          </div>
          <button
            ref={closeRef}
            type="button"
            onClick={onClose}
            aria-label={closeLabel}
            title={closeLabel}
            className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-ink/45 outline-none transition hover:bg-ink/[0.06] hover:text-ink focus-visible:ring-2 focus-visible:ring-deep-violet/40 dark:text-fog/45 dark:hover:bg-fog/[0.08]"
          >
            ×
          </button>
        </div>
        <div className="mt-5">{children}</div>
      </div>
    </div>,
    document.body,
  );
}
