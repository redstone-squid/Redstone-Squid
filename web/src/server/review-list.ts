import type { APIContext } from "astro";
import { readPreference, writePreference } from "./cookies";

/** Whether the list beside a review item is hidden, after saving the choice in `list`, if any. */
export function reviewListHidden(
  context: Pick<APIContext, "cookies">,
  list: "shown" | "hidden" | undefined,
): boolean {
  if (list !== undefined)
    writePreference(context, "review_list", list === "hidden" ? list : undefined);
  return (list ?? readPreference(context, "review_list")) === "hidden";
}
