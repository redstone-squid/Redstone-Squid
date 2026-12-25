import type { APIRoute } from "astro";
import { writePreference } from "@/server/cookies";
import { returnPath } from "@/server/session";
import { parseContrast, parseTheme } from "@/ui/themes";

/**
 * Save a display preference and send the visitor back to the page they were on.
 *
 * The form posts `theme` (`light` or `dark`) or `contrast` (`more` or `standard`); any other
 * value, such as `system`, deletes the preference so the page follows the device. `filters`
 * is `open` to start listings with their folded filters shown, or anything else to fold them
 * again; listings post it without a `return` and don't follow the redirect. `shortcuts`
 * is `off` to stop single-letter keyboard shortcuts, or anything else to allow them. `return` is
 * the page to go back to. Only paths on this site are followed; anything else goes home.
 * Astro's origin check rejects cross-site posts.
 */
export const POST: APIRoute = async (context) => {
  const form = await context.request.formData();
  const field = (name: string) => {
    const value = form.get(name);
    return typeof value === "string" ? value : undefined;
  };
  const theme = field("theme");
  if (theme !== undefined) writePreference(context, "theme", parseTheme(theme));
  const contrast = field("contrast");
  if (contrast !== undefined) writePreference(context, "contrast", parseContrast(contrast));
  const filters = field("filters");
  if (filters !== undefined)
    writePreference(context, "filters_more", filters === "open" ? "1" : undefined);
  const shortcuts = field("shortcuts");
  if (shortcuts !== undefined)
    writePreference(context, "shortcuts", shortcuts === "off" ? "off" : undefined);
  return context.redirect(returnPath(form.get("return")), 303);
};
