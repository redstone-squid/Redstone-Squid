import * as m from "@/locales/messages.gen";
import type { CreatorStats } from "@/generated/types.gen";

/** A creator's share card text: their build count and how many hold records, then any bio. */
export function creatorShareDescription(stats: CreatorStats, bio?: string | null): string {
  return [
    m.buildsCount({ count: stats.build_count }),
    stats.record_builds > 0 && m.creatorShareRecordBuilds({ count: stats.record_builds }),
    bio,
  ]
    .filter(Boolean)
    .join(" · ");
}
