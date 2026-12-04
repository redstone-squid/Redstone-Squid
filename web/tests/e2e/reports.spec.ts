import * as m from "@/locales/messages.gen";
import { signInAs } from "@tests/support/session";
import { expect, test } from "@tests/support/test";

test.use({ reducedMotion: "reduce" });

test("a moderator opens reports from the account menu and takes a meme down", async ({
  context,
  page,
}) => {
  await signInAs(context, "moderator");
  await page.goto("/");
  await page.getByRole("button", { name: "Lamp Keeper" }).click();
  await page.getByRole("link", { name: m.reportsTitle("en") }).click();
  await expect(page).toHaveURL(/\/review\/reports$/);

  const group = page.getByRole("article").filter({ hasText: m.reportsInvalid({ count: 1 }, "en") });
  await expect(group.getByText("Just a meme")).toBeVisible();
  await expect(group.getByText(/squidder/)).toBeVisible();
  await group.getByText(m.reportsTakeDown("en"), { exact: true }).first().click();
  await group.getByRole("textbox", { name: m.reportsTakeDownReason("en") }).fill("Not a door");
  await expect(page).toPassAxe();
  await group.getByRole("button", { name: m.reportsTakeDown("en") }).click();

  await expect(
    page.getByRole("status").filter({ hasText: m.reportsTakenDown("en") }),
  ).toBeVisible();
  await expect(page.getByText(m.reportsEmpty("en"))).toBeVisible();
});

test("members without the permission don't see reports in their menu", async ({
  context,
  page,
}) => {
  await signInAs(context, "member");
  await page.goto("/");
  await page.getByRole("button", { name: "Copper Fan" }).click();
  await expect(page.getByRole("link", { name: m.reportsTitle("en") })).toHaveCount(0);
});
