import * as m from "@/locales/messages.gen";
import { signInAs } from "@tests/support/session";
import { expect, openNavigation, test } from "@tests/support/test";

test.use({ reducedMotion: "reduce" });

test("an administrator finds someone, reviews and gives a role, then removes their access", async ({
  context,
  page,
}) => {
  await signInAs(context, "admin");
  await page.goto("/");
  await openNavigation(page, "en");
  await page.getByRole("button", { name: "Ana" }).click();
  await page.getByRole("link", { name: m.accessTitle("en") }).click();
  await page.getByRole("main").getByRole("searchbox").fill("cy");
  await page.getByRole("main").getByRole("searchbox").press("Enter");
  const people = page.getByRole("list", { name: m.accessPeople("en") });
  await people.getByRole("link", { name: "Cy" }).click();
  await expect(page.getByRole("link", { name: "Through @Builders" })).toBeVisible();
  await expect(page).toPassAxe();

  await page.getByRole("link", { name: m.accessAddRole("en") }).click();
  const dialog = page.getByRole("dialog");
  await dialog
    .getByRole("combobox", { name: m.accessRole("en") })
    .selectOption("Global administrator");
  await dialog.getByRole("button", { name: m.accessReview("en") }).click();
  await expect(
    dialog.getByRole("list", { name: m.accessGains({ names: "Cy", count: 1 }, "en") }),
  ).toContainText("build.submission.reject");
  await expect(page).toPassAxe();
  await dialog.getByRole("button", { name: m.accessSave("en") }).click();
  await expect(dialog).toHaveCount(0);
  const roles = page.getByRole("list", { name: m.accessRoles("en") });
  await expect(
    roles.getByRole("link", { name: "Global administrator", exact: true }),
  ).toBeVisible();

  await page.getByRole("link", { name: m.accessRemoveAll("en") }).click();
  await expect(
    dialog.getByRole("list", { name: m.accessKeeps({ names: "Cy", count: 1 }, "en") }),
  ).toContainText("From Trusted through @Builders");
  await dialog.getByRole("button", { name: m.accessRemove("en") }).click();
  await expect(roles.getByRole("listitem")).toHaveText([/Trusted/]);
});
