"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { loadLocale } from "@/lib/i18n/locales";

/**
 * Global 404. It renders outside the dashboard shell, so it reads the saved
 * locale itself and switches the copy + direction (Arabic and Urdu are RTL).
 *
 * The visual is a chat bubble whose dashed trail leads nowhere - the product
 * is messaging, and a "lost message" reads as ours instead of a generic
 * sad-face. Solid clay fills only; no gradients, no blur.
 */
const COPY = {
  en: {
    title: "This page left the chat.",
    body: "The link is broken or the page moved. Nothing on your account changed.",
    dashboard: "Back to dashboard",
    home: "Go home",
    code: "404 · page not found",
  },
  ar: {
    title: "هذه الصفحة غادرت المحادثة.",
    body: "الرابط غير صالح أو نُقلت الصفحة. لم يتغيّر أي شيء في حسابك.",
    dashboard: "العودة إلى لوحة التحكم",
    home: "الصفحة الرئيسية",
    code: "404 · الصفحة غير موجودة",
  },
} as const;

export default function NotFound() {
  const [locale, setLocale] = useState<"en" | "ar">("en");

  useEffect(() => {
    // Same key the dashboard's I18nProvider uses; English is the default and
    // the first paint, so there is no hydration mismatch.
    const saved = loadLocale();
    if (saved === "ar" || saved === "ur") setLocale("ar");
  }, []);

  const rtl = locale === "ar";
  const t = COPY[locale];

  return (
    <main
      dir={rtl ? "rtl" : "ltr"}
      className="flex min-h-screen flex-col items-center justify-center bg-fog px-4 py-10 dark:bg-ink"
    >
      <div className="clay-panel w-full max-w-md rounded-[24px] px-6 py-10 text-center sm:px-10">
        {/* Brand lockup */}
        <div className="flex items-center justify-center gap-2">
          <span
            aria-hidden
            className="flex h-7 w-7 items-center justify-center rounded-[8px] bg-ink text-[13px] font-bold text-fog dark:bg-fog dark:text-ink"
          >
            S
          </span>
          <span className="text-[14px] font-bold tracking-wide text-ink dark:text-fog">
            Sayvors
          </span>
        </div>

        {/* Lost-message illustration */}
        <div className="relative mx-auto mt-9 h-28 w-48" aria-hidden>
          <div
            className={`absolute top-0 flex h-16 w-28 items-center justify-center rounded-[20px] bg-ink text-[20px] font-bold tracking-[0.12em] text-white dark:bg-fog dark:text-ink ${
              rtl ? "right-0 rounded-br-[6px]" : "left-0 rounded-bl-[6px]"
            }`}
          >
            404
          </div>
          <div
            className={`absolute top-8 flex h-12 w-16 items-center justify-center rounded-[16px] border-2 border-dashed border-ink/25 dark:border-fog/25 ${
              rtl ? "left-0 rounded-bl-[6px]" : "right-0 rounded-br-[6px]"
            }`}
          >
            <svg
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              className={`h-5 w-5 text-ink/65 dark:text-fog/65 ${rtl ? "-scale-x-100" : ""}`}
            >
              <path d="M5 12h14M13 6l6 6-6 6" />
            </svg>
          </div>
          <div
            className={`absolute bottom-2 border-t-2 border-dashed border-ink/15 dark:border-fog/15 ${
              rtl ? "left-10 right-6" : "left-6 right-10"
            }`}
          />
          <span
            className={`absolute bottom-[-5px] h-2.5 w-2.5 rounded-full bg-red-500 ${
              rtl ? "left-8" : "right-8"
            }`}
          />
        </div>

        <h1 className="mt-8 text-[20px] font-bold tracking-tight text-ink dark:text-fog">
          {t.title}
        </h1>
        <p className="mx-auto mt-2 max-w-[36ch] text-[13px] leading-relaxed text-ink/65 dark:text-fog/65">
          {t.body}
        </p>

        <div className="mt-8 flex flex-col items-stretch justify-center gap-2 sm:flex-row">
          <Link
            href="/dashboard"
            className="clay-btn-primary flex h-10 items-center justify-center rounded-[16px] px-5 text-[13px] font-semibold"
          >
            {t.dashboard}
          </Link>
          <Link
            href="/"
            className="clay-btn-secondary flex h-10 items-center justify-center rounded-[16px] px-5 text-[13px] font-semibold"
          >
            {t.home}
          </Link>
        </div>

        <p className="mt-8 text-[11px] font-medium uppercase tracking-[0.18em] text-ink/65 dark:text-fog/65">
          {t.code}
        </p>
      </div>
    </main>
  );
}
