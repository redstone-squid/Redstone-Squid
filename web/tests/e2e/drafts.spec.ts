import * as m from "@/locales/messages.gen";
import { shareSessionWithIslands, signInAs } from "@tests/support/session";
import type { Page } from "@playwright/test";
import { expect, test } from "@tests/support/test";

/** Wait until the editor's island hydrates; its buttons do nothing before then. */
async function hydrated(page: Page) {
  const editor = page
    .locator("astro-island")
    .filter({ has: page.getByRole("button", { name: m.draftSubmit("en") }) });
  await expect(editor).toHaveCount(1);
  await expect(editor).not.toHaveAttribute("ssr");
}

// Each flow navigates between pages; reduced motion keeps axe off half-faded text.
test.use({ reducedMotion: "reduce" });

test.beforeEach(async ({ context, page }) => {
  await signInAs(context, "member");
  await shareSessionWithIslands(page, "member");
});

test("starts a door draft and saves answers as they are typed", async ({ page }) => {
  await page.goto("/me/builds");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(m.accountBuilds("en"));
  await page.getByRole("button", { name: "Door", exact: true }).click();
  await expect(page).toHaveURL(/\/drafts\/[\w-]+$/);
  // A new draft is named after its category until its answers say more.
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Door");
  await hydrated(page);
  const saved = page.waitForResponse((response) => response.url().endsWith("/changes"));
  await page.getByRole("textbox", { name: /Build name/ }).fill("Copper Bolt");
  await page.getByRole("textbox", { name: /Build name/ }).blur();
  expect((await saved).ok()).toBe(true);
  await expect(page).toPassAxe();

  await page.reload();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Copper Bolt");
  await page.goto("/me/builds");
  await expect(
    page
      .getByRole("list", { name: m.draftsContinue("en") })
      .getByRole("link", { name: "Copper Bolt" }),
  ).toBeVisible();
});

test("names the draft from its saved answers until it is given a name", async ({ page }) => {
  await page.goto("/me/builds");
  await page.getByRole("button", { name: "Door", exact: true }).click();
  await hydrated(page);
  const heading = page.getByRole("heading", { level: 1 });
  await expect(heading).toHaveText("Door");

  await page.getByRole("textbox", { name: /Clear opening width/ }).fill("3");
  await page.getByRole("textbox", { name: /Clear opening height/ }).fill("3");
  await page.getByRole("textbox", { name: /Clear opening height/ }).blur();
  await expect(heading).toHaveText("3x3 Door");

  await page.getByRole("textbox", { name: /Build name/ }).fill("Copper Bolt");
  await expect(heading).toHaveText("Copper Bolt");
});

test("lists what is missing instead of submitting an unfinished draft", async ({ page }) => {
  await page.goto("/me/builds");
  await page.getByRole("button", { name: "Door", exact: true }).click();
  await hydrated(page);
  await page.getByRole("button", { name: m.draftSubmit("en") }).click();
  const summary = page.getByRole("alert").filter({ hasText: m.draftBlockersTitle("en") });
  const missing = summary.getByRole("link", { name: /Clear opening width/ });
  await expect(missing).toBeVisible();
  await missing.click();
  await expect(page.locator("#field-opening_width")).toBeInViewport();
});

test("resumes the same edit draft from the build page", async ({ page }) => {
  await page.goto("/builds/1");
  await page.getByRole("button", { name: m.submissionEdit("en") }).click();
  await expect(page).toHaveURL(/\/drafts\/[\w-]+$/);
  const draft = page.url();
  await expect(page.getByRole("heading", { level: 1 })).toContainText(
    m.draftEditingTitle({ build: "" }, "en").trim(),
  );
  await expect(page.getByText(m.draftNoChanges("en"))).toBeVisible();

  await page.goto("/builds/1");
  await page.getByRole("button", { name: m.submissionEdit("en") }).click();
  await expect(page).toHaveURL(draft);
});

test("shows my builds in Chinese", async ({ page }) => {
  await page.goto("/zh-cn/me/builds");
  await expect(page.getByRole("heading", { name: m.draftsStart("zh-CN") })).toBeVisible();
});

test("lists submissions by review state and published builds by credit", async ({ page }) => {
  await page.goto("/drafts");
  await expect(page).toHaveURL("/me/builds");
  const main = page.getByRole("main");
  await expect(
    main.getByRole("list", { name: m.accountBuildsInReview("en") }).getByRole("link"),
  ).toHaveText(["Slime clock"]);
  await expect(
    main.getByRole("list", { name: m.accountBuildsNotAccepted("en") }).getByRole("link"),
  ).toHaveText(["Piston relay"]);
  const published = main.getByRole("list", { name: m.accountBuildsPublished("en") });
  await expect(published.getByRole("listitem").filter({ hasText: "Iris trapdoor" })).toContainText(
    m.accountBuildsSubmitted("en"),
  );
  await expect(page).toPassAxe();
});
