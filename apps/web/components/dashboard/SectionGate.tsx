"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useI18n } from "@/lib/i18n/I18nProvider";
import { loadWorkspaceContext, type WorkspaceContext } from "@/lib/permissions";
import { getEntitlements } from "@/lib/api-billing";
import {
  dashboardRoleTier,
  featureAllowed,
  roleAtLeast,
  type DashboardSection,
} from "@/lib/dashboard-ia";

/**
 * Presentation-only section access used by the six section shells.
 *
 * This lives outside react-query on purpose: shell tests render pages without
 * a QueryClientProvider, and a missing provider must never crash a route.
 * Access data is shared through the existing `loadWorkspaceContext` promise
 * and the API remains the enforcement point for every permission/package
 * check. Until context/entitlements arrive we fail open so a paying tenant
 * never sees a missing section flash on first paint.
 */
function validWorkspaceContext(
  ctx: WorkspaceContext | null,
): WorkspaceContext | null {
  if (!ctx) return null;
  if (typeof ctx.is_owner !== "boolean" || !Array.isArray(ctx.permissions)) {
    return null;
  }
  return ctx;
}

export function useSectionAccess(section: DashboardSection) {
  const [ctx, setCtx] = useState<WorkspaceContext | null>(null);
  const [features, setFeatures] = useState<Record<string, boolean> | null>(null);

  useEffect(() => {
    let active = true;
    loadWorkspaceContext()
      .then((value) => {
        if (active) setCtx(validWorkspaceContext(value));
      })
      .catch(() => {
        /* fail open: navigation is presentation only */
      });
    getEntitlements()
      .then((value) => {
        if (!active) return;
        if (value && typeof value.features === "object" && value.features !== null) {
          setFeatures(value.features);
        }
      })
      .catch(() => {
        /* fail open: unknown package keeps the section visible */
      });
    return () => {
      active = false;
    };
  }, []);

  const tier = dashboardRoleTier(ctx);
  return {
    roleAllowed: roleAtLeast(tier, section.minRole),
    packageAllowed: featureAllowed(features, section.featuresAny),
    tabAllowed: (tabFeatures?: string[]) => featureAllowed(features, tabFeatures),
    features,
    ready: ctx !== null && features !== null,
  };
}

/** Minimal role-denied screen for direct URLs outside a member's tier. */
export function SectionForbidden() {
  const { t } = useI18n();
  return (
    <div className="flex h-full items-center justify-center overflow-y-auto p-6">
      <div className="w-full max-w-md rounded-[8px] border border-[var(--ui-line)] bg-[var(--ui-surface)] p-8 text-center">
        <h1 className="text-[18px] font-bold text-[var(--ui-text)]">
          {t.permissions.title}
        </h1>
        <p className="mt-1.5 text-[13px] leading-relaxed text-[var(--ui-ink-2)]">
          {t.permissions.body}
        </p>
        <Link
          href="/dashboard"
          className="mt-5 inline-flex h-10 items-center justify-center rounded-[8px] bg-deep-violet px-5 text-[13px] font-bold text-white transition hover:bg-deep-violet/90"
        >
          {t.permissions.goBack}
        </Link>
      </div>
    </div>
  );
}
