import type { Page } from "@playwright/test";
import { LOCALES, localizePath } from "@/locales/locale";
import * as m from "@/locales/messages.gen";
import * as workbenchMessages from "@/locales/messages-workbench.gen";
import * as filtering from "@/locales/messages-filtering.gen";
import * as data from "@/locales/messages-data.gen";
import * as overlays from "@/locales/messages-overlays.gen";
import { GROUPS } from "@/workbench/groups";
import { expect, test } from "@tests/support/test";
import { captureForReview } from "@tests/support/review-screenshot";

async function settle(page: Page): Promise<void> {
  await page.evaluate(async () => {
    await document.fonts.ready;
    // Lazy images below the fold never load in a full-page capture unless asked to.
    for (const image of document.images) image.loading = "eager";
    await Promise.all(Array.from(document.images, (image) => image.decode().catch(() => null)));
  });
}

async function fitsViewport(page: Page): Promise<boolean> {
  return page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
}

for (const theme of ["light", "dark"] as const) {
  for (const locale of ["en", "zh-CN"] as const) {
    test(`${locale} / ${theme} / foundations`, async ({ page }, testInfo) => {
      await page.goto(localizePath(`/design-system?theme=${theme}`, locale));
      await settle(page);
      await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
      await expect(page.locator('meta[name="robots"]')).toHaveAttribute(
        "content",
        "noindex,nofollow",
      );
      expect(await fitsViewport(page)).toBe(true);
      await expect(page).toPassAxe();
      const name = `foundations-${locale}-${theme}`;
      await captureForReview(page, testInfo, name, "disabled");
    });
  }

  for (const group of Object.keys(GROUPS)) {
    test(`${theme} / ${group}`, async ({ page }, testInfo) => {
      await page.goto(`/design-system/${group}?theme=${theme}`);
      await settle(page);
      const title = GROUPS[group as keyof typeof GROUPS]("en");
      await expect(page.getByRole("heading", { level: 1, name: title, exact: true })).toBeVisible();
      expect(await fitsViewport(page)).toBe(true);
      await expect(page).toHaveAlignedControls();
      // These pages repeat a part in several states, so its landmarks share names.
      await expect(page).toPassAxe({
        disableRules: ["patterns", "buildpage", "records", "history", "polls"].includes(group)
          ? ["landmark-unique"]
          : [],
      });
      const name = `${group}-${theme}`;
      await captureForReview(page, testInfo, name, "disabled");
    });
  }
}

test.describe("with high contrast", () => {
  test.use({ contrast: "more" });

  for (const theme of ["light", "dark"] as const) {
    for (const group of ["data", "feedback", "forms", "pickers"] as const) {
      test(`${theme} / ${group}`, async ({ page }, testInfo) => {
        await page.goto(`/design-system/${group}?theme=${theme}`);
        await settle(page);
        await expect(page).toPassAxe();
        await captureForReview(page, testInfo, `${group}-${theme}-high-contrast`, "disabled");
      });
    }
  }
});

test.describe("with JavaScript disabled", () => {
  test.use({ javaScriptEnabled: false });

  test("submissions preview links render a single scenario and preserve appearance", async ({
    page,
  }) => {
    await page.goto("/zh-cn/design-system/submissions?theme=dark&contrast=more");
    await expect(page.locator("#submissionlayout, #drafteditor")).toHaveCount(0);

    const sections = page.getByRole("navigation", {
      name: workbenchMessages.storySubmissions("zh-CN"),
      exact: true,
    });
    const scenarios = page.getByRole("navigation", {
      name: workbenchMessages.storySubmissionScenario("zh-CN"),
      exact: true,
    });
    await sections
      .getByRole("link", { name: workbenchMessages.storyDraftEditorTitle("zh-CN") })
      .click();
    await expect(page.locator("#drafteditor")).toBeVisible();
    await expect(scenarios.locator('a[aria-current="true"]')).toHaveText(
      workbenchMessages.storyNewSubmission("zh-CN"),
    );
    await scenarios
      .getByRole("link", { name: workbenchMessages.storySharedReadOnly("zh-CN") })
      .click();
    await expect(page).toHaveURL(
      /\/zh-cn\/design-system\/submissions\/draft-editor\?theme=dark&contrast=more&scenario=shared$/,
    );

    await sections
      .getByRole("link", { name: workbenchMessages.storySubmissionReviewTitle("zh-CN") })
      .click();
    await scenarios
      .getByRole("link", { name: workbenchMessages.storyRejectedWithFeedback("zh-CN") })
      .click();
    await page.reload();
    await expect(page.locator("#submissionlayout")).toBeVisible();
    await expect(page.locator("#drafteditor")).toHaveCount(0);
    await expect(scenarios.locator('a[aria-current="true"]')).toHaveText(
      workbenchMessages.storyRejectedWithFeedback("zh-CN"),
    );
    await expect(page.locator("html")).toHaveAttribute("data-contrast", "more");
  });

  test("renders stories on the server and switches theme with a link", async ({ page }) => {
    await page.goto("/design-system/builds?theme=dark");
    await expect(
      page.getByRole("heading", { name: "Copper Bolt 5×5", level: 3 }).first(),
    ).toBeVisible();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
    await page.goto("/design-system?theme=dark");
    await page.getByRole("link", { name: workbenchMessages.workbenchLightTheme("en") }).click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
    await expect(page).toHaveURL(/\?theme=light$/);
    const contrast = page.getByRole("navigation", { name: m.footerContrast("en"), exact: true });
    await contrast.getByRole("link", { name: m.footerContrastMore("en") }).click();
    await expect(page.locator("html")).toHaveAttribute("data-contrast", "more");
    await page
      .getByRole("navigation")
      .getByRole("link", { name: m.trialTitle("en") })
      .click();
    await expect(page).toHaveURL(/design-system-trial\?theme=light&contrast=more$/);
    await contrast
      .getByRole("link", { name: workbenchMessages.workbenchDefaultContrast("en") })
      .click();
    await expect(page).toHaveURL(/design-system-trial\?theme=light$/);
    expect(
      (await page.context().cookies()).filter(({ name }) => /theme|contrast/.test(name)),
    ).toEqual([]);
  });
});

test.describe("native workbench forms", () => {
  test.use({ javaScriptEnabled: false });

  test("preserves locale, appearance and repeated fields through filter and reset", async ({
    page,
  }) => {
    await page.goto("/zh-cn/design-system/filtering?theme=dark&contrast=more&tag=a&tag=b");
    const form = page.getByRole("form", { name: filtering.storyFilters("zh-CN"), exact: true });
    await form.getByRole("combobox").selectOption("extender");
    await form.getByRole("checkbox").uncheck();
    await form.getByRole("button", { name: filtering.storyApplyFilters("zh-CN") }).click();
    const retained = "/zh-cn/design-system/filtering?theme=dark&contrast=more&tag=a&tag=b&q=door";
    await expect(page).toHaveURL(
      (url) => url.pathname + url.search === `${retained}&category=extender`,
    );
    await form.getByRole("link", { name: filtering.storyReset("zh-CN") }).click();
    await expect(page).toHaveURL((url) => url.pathname + url.search === retained);
  });
});

test("keeps the theme and query when changing language", async ({ page }) => {
  await page.goto("/design-system/data?theme=dark");
  await page
    .getByLabel(`${LOCALES.en.short} · ${LOCALES.en.label} · ${m.navLanguage("en")}`)
    .click();
  await page.getByRole("link", { name: LOCALES["zh-CN"].label }).click();
  await expect(page).toHaveURL(/\/zh-cn\/design-system\/data\?theme=dark$/);
  await expect(page.getByRole("heading", { level: 1, name: GROUPS.data("zh-CN") })).toBeVisible();
  await page.getByText(data.storyDoorEvidence("zh-CN"), { exact: true }).click();
  await expect(page.getByText(data.storyMeasuredWithATickCounterOnJava1("zh-CN"))).toBeVisible();
});

test("reflows at 320px and retains controls in forced colours", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 800 });
  await page.emulateMedia({ forcedColors: "active" });
  await page.goto("/zh-cn/design-system/overlays");
  await page.keyboard.press("Tab");
  const skipLink = page.getByRole("link", {
    name: workbenchMessages.workbenchSkipToContent("zh-CN"),
  });
  await expect(skipLink).toBeFocused();
  await expect(skipLink).toBeInViewport();
  expect(await fitsViewport(page)).toBe(true);
  const newDraft = page.getByRole("button", { name: workbenchMessages.workbenchNewDraft("zh-CN") });
  await expect(newDraft).toBeEnabled();
  await newDraft.click();
  await expect(page.getByRole("dialog")).toBeVisible();
});

test("chooses a fixture suggestion using the keyboard", async ({ page }) => {
  await page.goto("/design-system/pickers");
  const input = page.getByRole("combobox", {
    name: workbenchMessages.workbenchMinecraftVersion("en"),
    exact: true,
  });
  await input.fill("Java");
  await expect(page.getByRole("option", { name: "Java 1.21.4" })).toBeVisible();
  await input.press("ArrowDown");
  await input.press("Enter");
  await expect(input).toHaveValue("Java 1.21.4");
  await expect(input).toHaveAttribute("aria-expanded", "false");
});

test("searches a picker and steps through its links using the keyboard", async ({ page }) => {
  await page.goto("/design-system/overlays");
  const trigger = page.getByRole("button", {
    name: `${overlays.storyJava("en")} · ${overlays.storyAllTime("en")}`,
  });
  await expect(page.locator("astro-island[ssr]").filter({ has: trigger })).toHaveCount(0);
  await trigger.click();
  const search = page.getByRole("searchbox", { name: overlays.storyFindVersion("en") });
  await expect(search).toBeFocused();
  await search.fill("1.20");
  const panel = page.getByRole("dialog", { name: overlays.storyVersion("en") }).first();
  await expect(panel.getByRole("link")).toHaveText(["1.20.6", "1.20.4", "1.20.1"]);
  await search.press("ArrowDown");
  await page.keyboard.press("ArrowDown");
  await expect(panel.getByRole("link", { name: "1.20.4" })).toBeFocused();
  await page.keyboard.press("ArrowUp");
  await page.keyboard.press("ArrowUp");
  await expect(search).toBeFocused();
  // The edition switch keeps the search and lists the other edition's releases in place.
  // On touch screens the label's larger hit area covers its text, so click the label itself.
  await panel.locator("label", { hasText: overlays.storyBedrock("en") }).click();
  await search.fill("1.21");
  await search.press("Enter");
  await expect(page).toHaveURL(/#picker-bedrock-latest$/);
});

test("shows image fallbacks after hydration", async ({ page }) => {
  await page.goto("/design-system/data");
  const fallback = page.getByText("Preview could not be loaded");
  // The image loads lazily, so it fails, and shows its fallback, only once scrolled near.
  await fallback.evaluate((element) => element.scrollIntoView());
  await expect(fallback).toBeVisible();
});
