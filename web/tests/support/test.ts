import { readFileSync } from "node:fs";
import AxeBuilder from "@axe-core/playwright";
import { test as base, expect as baseExpect, type Page } from "@playwright/test";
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
 */
const fixtureImage = readFileSync("public/fixtures/copper-door.svg");

export const test = base.extend<{ browserDiagnostics: undefined; fixtureMedia: undefined }>({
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
    async ({ page }, use) => {
      const errors: string[] = [];
      page.on("pageerror", (error) => {
        // fixtureMedia's route makes Playwright intercept every request, and Chromium then
        // sometimes reveals the next page before it sees its view transition opt-in and
        // rejects the transition. Without interception, as in production, it does not happen.
        if (!error.message.endsWith("ViewTransition opt-in disabled")) errors.push(error.message);
      });
      page.on("console", (message) => {
        // WebKit refuses speculation-rule prefetches over HTTP and logs it as an error. The test
        // servers are HTTP, and production is HTTPS, so this says nothing about the page.
        if (message.type() === "error" && !message.text().startsWith("Prefetch request denied"))
          errors.push(message.text());
      });
      await use(undefined);
      baseExpect(errors, "Unexpected browser or hydration errors").toEqual([]);
    },
    { auto: true },
  ],
});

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
