import type { ReviewItem } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import { catalogueReference } from "@/locales/openings";

/** "Waiting 3 days" since `date`, for items in the review queue. */
export const waitingSince = (date: string): string =>
  m.reviewWaiting({
    days: Math.max(0, Math.floor((Date.now() - Date.parse(date)) / 86_400_000)),
  });

/** What a submission is called in the review queue. */
export const queuedTitle = (item: ReviewItem): string =>
  item.build
    ? catalogueReference(item.build.catalogue_name)
    : (item.submission?.submission.title ??
      m.submissionBuildNumber({ id: item.submission?.submission.build_id ?? 0 }));
