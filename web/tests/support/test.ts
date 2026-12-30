import { readFileSync } from "node:fs";
import AxeBuilder from "@axe-core/playwright";
import { test as base, expect as baseExpect, type Page } from "@playwright/test";
import * as m from "@/locales/messages.gen";
import { misalignedRows } from "./alignment";

/**
 * Playwright `test` and `expect` for every browser spec.
 *
 * Each test fails if the page logs a console error or throws, which catches hydration
 * failures that assertions miss. `await expect(page).toPassAxe()` fails on any axe violation.
 * Fixture media URLs on media.fixture.invalid are served locally; `broken.png` is not an image,
 * so pages can show their broken-image fallback. `toHaveAlignedControls()` fails when controls
 * side by side start at different heights (see `misalignedRows`). `toPassAxe` takes
 * `disableRules` for a page that breaks a rule on purpose; say why where it is used.
 * `test.use({ expectedStatuses: [422] })` lets a spec load pages with those error statuses,
 * such as a form answered with its validation errors, which browsers log as console errors.
 */
const fixtureImage = readFileSync("public/fixtures/copper-door.svg");

const FAILED_LOAD = /^Failed to load resource: the server responded with a status of (\d+)/;

export const test = base.extend<{
  browserDiagnostics: undefined;
  fixtureMedia: undefined;
  expectedStatuses: number[];
}>({
  expectedStatuses: [[], { option: true }],
  fixtureMedia: [
    async ({ page }, use) => {
      await page.route("https://media.fixture.invalid/**", (route) =>
        route.fulfill(
          route.request().url().endsWith("/broken.png")
            ? { contentType: "image/png", body: "not an image" }
            : { contentType: "image/svg+xml", body: fixtureImage },
        ),
      );
      await use(undefined);
    },
    { auto: true },
  ],
  browserDiagnostics: [
    async ({ page, expectedStatuses }, use) => {
      const errors: string[] = [];
      const expected = (text: string) =>
        expectedStatuses.includes(Number(FAILED_LOAD.exec(text)?.[1]));
      page.on("pageerror", (error) => {
        // fixtureMedia's route makes Playwright intercept every request, and Chromium then
        // sometimes reveals the next page before it sees its view transition opt-in and
        // rejects the transition. Without interception, as in production, it does not happen.
        if (!error.message.endsWith("ViewTransition opt-in disabled")) errors.push(error.message);
      });
      page.on("console", (message) => {
        // WebKit refuses speculation-rule prefetches over HTTP and logs it as an error. The test
        // servers are HTTP, and production is HTTPS, so this says nothing about the page.
        const text = message.text();
        if (
          message.type() === "error" &&
          !text.startsWith("Prefetch request denied") &&
          !expected(text)
        )
          errors.push(text);
      });
      await use(undefined);
      baseExpect(errors, "Unexpected browser or hydration errors").toEqual([]);
    },
    { auto: true },
  ],
});

/** Open the primary links and account actions when the header has collapsed. */
export async function openNavigation(page: Page, locale: "en" | "zh-CN") {
  const navigation = page.getByRole("navigation", { name: m.navPrimary(locale) });
  const menu = navigation.getByRole("button", { name: m.navMenu(locale), exact: true });
  if (await menu.isVisible()) await menu.click();
  return navigation;
}

/** Open the door records' filter rows, which phones fold away. `active` filters are in use. */
export async function openFilterRows(page: Page, active: number) {
  const toggle = page.getByText(m.recordsFilterToggle({ count: active }, "en"), { exact: true });
  if (await toggle.isVisible()) await toggle.click();
}

/** Open one queue of the review page, whose list is in a sheet on narrow screens. */
export async function openReviewQueue(page: Page, name: string) {
  const queue = page
    .getByRole("navigation", { name: m.reviewQueues("en") })
    .getByRole("link", { name });
  if (!(await queue.isVisible()))
    await page.getByRole("button", { name: m.reviewQueues("en"), exact: true }).click();
  await queue.click();
}

export const expect = baseExpect.extend({
  async toHaveAlignedControls(page: Page) {
    const problems = await misalignedRows(page);
    return {
      name: "toHaveAlignedControls",
      pass: problems.length === 0,
      message: () =>
        this.isNot
          ? "Expected misaligned controls"
          : `Controls side by side start at different heights:\n${problems.join("\n")}`,
    };
  },
  async toPassAxe(page: Page, options: { disableRules?: string[] } = {}) {
    const { violations } = await new AxeBuilder({ page })
      .disableRules(options.disableRules ?? [])
      .analyze();
    const summary = violations.map(
      (violation) =>
        `${violation.id}: ${violation.help} (${violation.nodes.map((node) => node.target.join(" ")).join(", ")})`,
    );
    return {
      name: "toPassAxe",
      pass: violations.length === 0,
      message: () =>
        this.isNot ? "Expected axe violations" : `Axe violations:\n${summary.join("\n")}`,
    };
  },
});
