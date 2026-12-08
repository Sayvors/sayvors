import Link from "next/link";

/**
 * Global 404. It renders outside the dashboard shell (no I18nProvider at the
 * root), so the copy is English and the layout owns the whole viewport.
 *
 * The visual is a chat bubble whose dashed trail leads nowhere - the product
 * is messaging, and a "lost message" reads as ours instead of a generic
 * sad-face. Solid clay fills only; no gradients, no blur.
 */
export default function NotFound() {
  return (
    <main className="flex min-h-screen flex-col items-center justify-center bg-fog px-4 py-10 dark:bg-ink">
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

        {/* Lost-bubble illustration */}
        <div className="relative mx-auto mt-8 h-24 w-40" aria-hidden>
          <div className="absolute left-0 top-0 flex h-14 w-24 items-center justify-center rounded-[16px] rounded-bl-[4px] bg-ink text-[15px] font-bold tracking-[0.2em] text-fog dark:bg-fog dark:text-ink">
            404
          </div>
          <div className="absolute right-0 top-6 flex h-10 w-14 items-center justify-center rounded-[12px] rounded-br-[4px] border-2 border-dashed border-ink/25 dark:border-fog/25">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" className="h-5 w-5 text-ink/30 dark:text-fog/30">
              <path d="M5 12h14M13 6l6 6-6 6" />
            </svg>
          </div>
          <div className="absolute bottom-0 left-6 right-10 border-t-2 border-dashed border-ink/15 dark:border-fog/15" />
          <span className="absolute bottom-[-5px] right-8 h-2.5 w-2.5 rounded-full bg-coral" />
        </div>

        <h1 className="mt-8 text-[20px] font-bold tracking-tight text-ink dark:text-fog">
          This page left the chat.
        </h1>
        <p className="mx-auto mt-2 max-w-[34ch] text-[13px] leading-relaxed text-ink/50 dark:text-fog/50">
          The link is broken or the page moved. Nothing on your account
          changed.
        </p>

        <div className="mt-8 flex flex-col items-stretch justify-center gap-2 sm:flex-row">
          <Link
            href="/dashboard"
            className="clay-btn-primary flex h-10 items-center justify-center rounded-[16px] px-5 text-[13px] font-semibold"
          >
            Back to dashboard
          </Link>
          <Link
            href="/"
            className="clay-btn-secondary flex h-10 items-center justify-center rounded-[16px] px-5 text-[13px] font-semibold"
          >
            Go home
          </Link>
        </div>

        <p className="mt-8 text-[11px] font-medium uppercase tracking-[0.18em] text-ink/30 dark:text-fog/30">
          404 · page not found
        </p>
      </div>
    </main>
  );
}
