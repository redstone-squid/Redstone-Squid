import type { PublicBuildSummary, ReviewItem } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import { catalogueReference } from "@/locales/openings";

/** One line of the review queue's list, with why it waits. */
export type QueueRow = {
  id: string;
  href: string;
  title: string;
  description: string;
  meta: string[];
  build: PublicBuildSummary | null;
};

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
