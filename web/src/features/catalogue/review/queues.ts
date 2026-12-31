import * as m from "@/locales/messages.gen";
import type { ReviewQueueKey } from "@/navigation/review";

export const queueLabels = {
  submissions: m.reviewTabSubmissions,
  attention: m.reviewTabAttention,
  corrections: m.reviewTabCorrections,
  reports: m.reportsTitle,
  versions: m.reviewTabVersions,
  claims: m.reviewTabClaims,
  issues: m.reviewTabIssues,
  sizes: m.reviewTabSizes,
  tags: m.reviewTabTags,
} satisfies Record<ReviewQueueKey, () => string>;
