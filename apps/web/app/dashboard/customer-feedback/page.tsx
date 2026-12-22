"use client";

import ReviewFeedbackPanel from "@/components/dashboard/ReviewFeedbackPanel";
import { useI18n } from "@/lib/i18n/I18nProvider";

export default function CustomerFeedbackPage() {
  const { t } = useI18n();
  const l = t.reviews.log;

  return (
    <div className="h-full overflow-y-auto px-4 pb-24 pt-5 sm:px-6 sm:pt-6">
      <div className="mx-auto max-w-5xl">
        <h1 className="text-[20px] font-bold text-ink dark:text-fog">
          {l.feedbackTitle}
        </h1>
        <p className="mt-1 text-[13px] text-ink/55 dark:text-fog/55">
          {l.feedbackBody}
        </p>
        <div className="mt-5">
          <ReviewFeedbackPanel showIntro={false} />
        </div>
      </div>
    </div>
  );
}
