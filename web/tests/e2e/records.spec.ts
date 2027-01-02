import * as m from "@/locales/messages.gen";
import { buildKindLabel, recordCriterionLabel, versionScopeLabel } from "@/locales/vocabulary.gen";
import { expect, openFilterRows, openNavigation, test } from "@tests/support/test";

/** The edition and version picker's button. */
const scope = (locale: "en" | "zh-CN") =>
  m.recordsScopeCurrent(
    {
      edition: m.recordsEditionJava(locale),
      version: versionScopeLabel("all_time", locale),
    },
    locale,
  );

test("opens the records section on Java and switches to Bedrock with the filters kept", async ({
  page,
}) => {
  await page.goto("/zh-cn/records");
  await expect(page).toHaveURL("/zh-cn/records/java");
  await page.getByRole("link", { name: new RegExp(buildKindLabel("extender", "zh-CN")) }).click();
  const picker = page.getByRole("button", { name: scope("zh-CN") });
  await expect(page.locator("astro-island[ssr]").filter({ has: picker })).toHaveCount(0);
  await picker.click();
  // Hydrated, the edition switches the list in place, so another edition is one load away.
  const panel = page.getByRole("dialog", { name: m.recordsScope("zh-CN") });
  await panel.locator("label", { hasText: m.recordsEditionBedrock("zh-CN") }).click();
  await expect(panel.getByRole("radio", { name: m.recordsEditionBedrock("zh-CN") })).toBeChecked();
  await panel.getByRole("link", { name: versionScopeLabel("all_time", "zh-CN") }).click();
  await expect(page).toHaveURL("/zh-cn/records/bedrock?kind=extender");
  await expect(page.getByText(m.recordsNoMatch("zh-CN"))).toBeVisible();
});

test.describe("without JavaScript", () => {
  test.use({ javaScriptEnabled: false });

  test("retains a release through record detail and returns with the browser's own URL", async ({
    page,
  }) => {
    await page.goto("/records/java?view=table&criterion=fastest_smallest&version=1.21.6");
    await page.getByRole("link", { name: "12 gt", exact: true }).click();
    await expect(page).toHaveURL(/\/records\/java\/11-[^?]+\?version=1\.21\.6$/);

    const navigation = await openNavigation(page, "en");
    await navigation.getByRole("link", { name: m.navRecords("en") }).click();
    await expect(page).toHaveURL("/records/java?version=1.21.6");
    await page.goBack();
    await expect(page).toHaveURL(/\/records\/java\/11-[^?]+\?version=1\.21\.6$/);
    await page.goBack();
    await expect(page).toHaveURL(
      "/records/java?view=table&criterion=fastest_smallest&version=1.21.6",
    );
  });
});

test("applies a typed opening on Enter and shows why the API rejects one", async ({ page }) => {
  await page.goto("/records/java?tag=flush");
  // "Other patterns" also starts with this word.
  const pill = page.getByRole("button", {
    name: new RegExp(`^${m.doorOpeningOther("en")}(?! patterns)`),
  });
  const field = page.getByRole("textbox", { name: m.doorOpeningLabel("en") });
  // Before the filters hydrate, Enter would load the page instead of swapping the results.
  const button = page.locator("button", { hasText: m.doorOpeningOther("en") });
  await expect(page.locator("astro-island[ssr]").filter({ has: button })).toHaveCount(0);
  await openFilterRows(page, 1);
  await pill.click();
  await field.fill("nxn");
  await field.press("Enter");
  await expect(page).toHaveURL("/records/java?tag=flush&opening=nxn");
  await expect(page.getByText(m.recordsNoMatch("en"))).toBeHidden();

  // The criterion sits inside the hydrated filters but swaps on its own, so it keeps up.
  const criteria = page.getByRole("navigation", { name: m.recordsCriterion("en") });
  await criteria.getByRole("link", { name: recordCriterionLabel("fastest", "en") }).click();
  await expect(page).toHaveURL("/records/java?tag=flush&opening=nxn&criterion=fastest");
  await expect(
    criteria.getByRole("link", { name: recordCriterionLabel("fastest", "en") }),
  ).toHaveAttribute("aria-current", "true");
  await page.goBack();
  await expect(page).toHaveURL("/records/java?tag=flush&opening=nxn");

  // The fixture API rejects this one; the panel closes, so the row says why and the field
  // keeps the expression.
  await pill.click();
  await field.fill("3x3x3x3");
  await field.press("Enter");
  await expect(page).toHaveURL("/records/java?tag=flush&opening=3x3x3x3");
  const error = page.getByText("Check the search syntax and try again.");
  await expect(error.filter({ visible: true })).toHaveCount(1);
  await pill.click();
  await expect(field).toHaveValue("3x3x3x3");
  await expect(page).toPassAxe();
});

test("previews a credited creator on hover and leaves the card when the pointer moves on", async ({
  page,
}) => {
  await page.goto("/records/java/11");
  await page.getByRole("link", { name: "CircuitSage" }).hover();
  const card = page.locator("[popover]:popover-open");
  await expect(card).toContainText(m.creatorPreviewBuilds({ count: 1 }, "en"));
  await page.getByRole("link", { name: "Thunderbolt Copper Bolt 5×5" }).hover();
  await expect(card).toBeHidden();
});
