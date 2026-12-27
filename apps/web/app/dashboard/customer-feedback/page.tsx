"use client";

import ReviewFeedbackPanel from "@/components/dashboard/ReviewFeedbackPanel";
import { useI18n } from "@/lib/i18n/I18nProvider";

export default function CustomerFeedbackPage() {
  const { t } = useI18n();
  const l = t.reviews.log;

  return (
    <div className="team-ui h-full overflow-y-auto px-4 pb-24 pt-5 sm:px-6 sm:pt-6">
      <div className="mx-auto max-w-5xl">
        <h1 className="text-[20px] font-bold text-[var(--ui-text)]">
          {l.feedbackTitle}
        </h1>
        <p className="mt-1 text-[13px] text-[var(--ui-ink-2)]">
          {l.feedbackBody}
        </p>
        <div className="mt-5">
          <ReviewFeedbackPanel showIntro={false} />
        </div>
      </div>
    </div>
  );
}
