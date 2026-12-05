"use client";

import { useEffect, useState } from "react";

import { useI18n } from "@/lib/i18n/I18nProvider";
import {
  subscribePermissionDenied,
  type PermissionDeniedDetail,
} from "@/lib/permission-denied";

/* Global "your role does not include this" dialog.
 *
 * Fires on any API 403 whose detail is "Missing permission: <perm>", no
 * matter which call site triggered it. Mounted once in the dashboard layout.
 * The caller already surfaced its own friendly error; this explains why.
 */
export default function PermissionPrompt() {
  const { t } = useI18n();
  const copy = t.permissions;
  const [denial, setDenial] = useState<PermissionDeniedDetail | null>(null);

  useEffect(() => subscribePermissionDenied((d) => setDenial(d)), []);

  useEffect(() => {
    if (!denial) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setDenial(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [denial]);

  if (!denial) return null;

  return (
    <div
      className="fixed inset-0 z-[90] flex items-center justify-center bg-ink/60 p-4 dark:bg-black/70"
      role="dialog"
      aria-modal="true"
      aria-label={copy.title}
      onClick={() => setDenial(null)}
    >
      <div
        className="w-full max-w-sm rounded-[8px] bg-white p-6 text-ink shadow-[0_1px_0_rgba(255,255,255,0.9)_inset,0_24px_48px_-16px_rgba(20,16,31,0.45)] dark:bg-ink dark:text-fog dark:shadow-[0_1px_0_rgba(255,255,255,0.08)_inset,0_24px_48px_-16px_rgba(0,0,0,0.8)]"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex h-11 w-11 items-center justify-center rounded-[8px] bg-[#F4F2F7] text-[#3D1D6E] dark:bg-fog/[0.08] dark:text-violet-soft">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" className="h-5 w-5" aria-hidden>
            <rect x="5" y="10" width="14" height="10" rx="2" />
            <path d="M8 10V7a4 4 0 0 1 8 0v3" strokeLinecap="round" />
          </svg>
        </div>
        <h2 className="mt-4 text-[18px] font-bold tracking-tight">{copy.title}</h2>
        <p className="mt-1.5 text-[13px] leading-5 text-ink/60 dark:text-fog/60">{copy.body}</p>
        {denial.permission ? (
          <p className="mt-3 inline-block rounded-full bg-[#F4F2F7] px-3 py-1 text-[11px] font-semibold text-[#3B2D5E] dark:bg-fog/[0.08] dark:text-fog/70">
            {copy.missing.replace("{permission}", denial.permission)}
          </p>
        ) : null}
        <div className="mt-5 flex">
          <button
            type="button"
            autoFocus
            onClick={() => setDenial(null)}
            className="h-11 flex-1 rounded-[8px] bg-deep-violet text-[13px] font-bold text-white shadow-[0_1px_0_rgba(255,255,255,0.25)_inset,0_8px_16px_-8px_rgba(61,29,110,0.8)] transition active:translate-y-[2px] active:scale-[0.98] focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet"
          >
            {copy.close}
          </button>
        </div>
      </div>
    </div>
  );
}
