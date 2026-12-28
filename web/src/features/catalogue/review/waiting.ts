import * as m from "@/locales/messages.gen";

/** "Waiting 3 days" since `date`, for items in the review queue. */
export const waitingSince = (date: string): string =>
  m.reviewWaiting({
    days: Math.max(0, Math.floor((Date.now() - Date.parse(date)) / 86_400_000)),
  });
