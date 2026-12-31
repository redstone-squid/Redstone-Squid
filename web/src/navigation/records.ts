import { text } from "@/navigation/query";
import { defineDynamicRoute } from "@/navigation/route";

export const EDITIONS = ["Java", "Bedrock"] as const;
type Edition = (typeof EDITIONS)[number];

/** `scope` is `all_time`, a release number or an alias such as `up_to_date`; `version` in addresses. */
export type RecordScope = { edition: Edition; scope: string };

declare module "@/navigation/route" {
  // eslint-disable-next-line @typescript-eslint/consistent-type-definitions -- Context keys use interface merging.
  interface NavigationContext {
    recordScope?: RecordScope;
  }
}

export const recordDetail = defineDynamicRoute(
  "/records/:edition/:id",
  { version: text },
  ({ recordScope }, { edition }) =>
    recordScope?.edition.toLowerCase() === edition && recordScope.scope !== "all_time"
      ? { version: recordScope.scope }
      : {},
);

export function recordDetailRoute(edition: Edition, id: number | string, slug = "") {
  return recordDetail({
    edition: edition.toLowerCase(),
    id: slug === "" ? id : `${id}-${slug}`,
  });
}
