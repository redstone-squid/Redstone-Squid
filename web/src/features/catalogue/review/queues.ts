import * as m from "@/locales/messages.gen";
import type { ReviewQueueKey } from "@/navigation/review";

export const queueLabels = {
  submissions: m.reviewTabSubmissions,
  reports: m.reportsTitle,
  versions: m.reviewTabVersions,
  claims: m.reviewTabClaims,
  files: m.reviewTabFiles,
  questions: m.reviewTabQuestions,
  names: m.reviewTabNames,
  tags: m.reviewTabTags,
} satisfies Record<ReviewQueueKey, () => string>;
