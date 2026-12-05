"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

import { useI18n } from "@/lib/i18n/I18nProvider";
import { canAccess, permissionForPath } from "@/lib/permissions";
import { useTeamContext } from "@/lib/use-team-context";

/* Route-level RBAC gate.
 *
 * The API is the enforcement point; this keeps a member from landing on a
 * page whose primary data they cannot read. It fails open while the context
 * is unknown (loading or the endpoint failed), so it can never hide a page
 * that would have worked. Unmapped routes render untouched.
 */
export default function PermissionGate({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const { t } = useI18n();
  const copy = t.permissions;
  const permission = permissionForPath(pathname);
  const contextQuery = useTeamContext(permission !== null);

  // Unknown context (loading/failed) renders the page: the API still
  // enforces, and a flaky context call must never hide a working page.
  if (!permission || contextQuery.data === undefined || canAccess(contextQuery.data, permission)) {
    return <>{children}</>;
  }

  return (
    <div className="flex h-full items-center justify-center overflow-y-auto p-6">
      <div className="w-full max-w-md rounded-[8px] border border-[var(--ui-line)] bg-white p-8 text-center dark:bg-ink">
        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-[#F4F2F7] text-[#3D1D6E] dark:bg-fog/[0.08] dark:text-violet-soft">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" className="h-5 w-5" aria-hidden>
            <rect x="5" y="10" width="14" height="10" rx="2" />
            <path d="M8 10V7a4 4 0 0 1 8 0v3" strokeLinecap="round" />
          </svg>
        </div>
        <h1 className="mt-4 text-[18px] font-bold text-[#14101F] dark:text-fog">{copy.title}</h1>
        <p className="mt-1.5 text-[13px] leading-relaxed text-[#3B2D5E] dark:text-fog/60">
          {copy.body}
        </p>
        <p className="mt-3 inline-block rounded-full bg-[#F4F2F7] px-3 py-1 text-[11px] font-semibold text-[#3B2D5E] dark:bg-fog/[0.08] dark:text-fog/70">
          {copy.missing.replace("{permission}", permission)}
        </p>
        <div className="mt-5 flex justify-center">
          <Link
            href="/dashboard"
            className="inline-flex h-10 items-center justify-center rounded-[8px] bg-deep-violet px-5 text-[13px] font-bold text-white transition hover:bg-deep-violet/90 focus-visible:outline-[3px] focus-visible:outline-offset-2 focus-visible:outline-deep-violet"
          >
            {copy.goBack}
          </Link>
        </div>
      </div>
    </div>
  );
}
