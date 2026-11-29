import type { Page } from "@playwright/test";
import type { Locale } from "@/locales/locale";
import * as m from "@/locales/messages.gen";

/** Open the narrow header before using an action shared with the wide layout. */
export async function openHeader(page: Page, locale: Locale): Promise<void> {
  const menu = page
    .getByRole("banner")
    .getByRole("button", { name: m.navMenu(locale), exact: true });
  if (await menu.isVisible()) await menu.click();
}
