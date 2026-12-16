import { Suspense } from "react";

import LogoLoader from "@/components/LogoLoader";
import McpAuthorize from "@/components/integrations/McpAuthorize";
import { I18nProvider } from "@/lib/i18n/I18nProvider";

export default function McpAuthorizePage() {
  return (
    <I18nProvider>
      <Suspense
        fallback={
          <div className="flex min-h-screen items-center justify-center bg-[var(--ui-page)]">
            <LogoLoader size={28} />
          </div>
        }
      >
        <McpAuthorize />
      </Suspense>
    </I18nProvider>
  );
}
