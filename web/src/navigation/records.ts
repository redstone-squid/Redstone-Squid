import type { RecordView } from "@/generated/types.gen";
import { text } from "@/navigation/query";
import { defineDynamicRoute } from "@/navigation/route";

export const recordDetail = defineDynamicRoute(
  "/records/:edition/:id",
  { version: text },
  ({ recordScope }, { edition }) =>
    recordScope?.edition.toLowerCase() === edition && recordScope.scope !== "all_time"
      ? { version: recordScope.scope }
      : {},
);

export function recordDetailRoute(edition: RecordView["edition"], id: number | string, slug = "") {
  return recordDetail({
    edition: edition.toLowerCase(),
    id: slug === "" ? id : `${id}-${slug}`,
  });
}
