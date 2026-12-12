import * as m from "@/locales/messages.gen";
import { signInAs } from "@tests/support/session";
import { expect, openNavigation, test } from "@tests/support/test";

test.use({ reducedMotion: "reduce" });

test("a moderator opens the review queue and takes a meme down", async ({ context, page }) => {
  await signInAs(context, "moderator");
  await page.goto("/");
  await openNavigation(page, "en");
  await page.getByRole("button", { name: "Lamp Keeper" }).click();
  await page.getByRole("link", { name: m.submissionReviewQueue("en") }).click();
  const queues = page.getByRole("navigation", { name: m.reviewQueues("en") });
  await queues.getByRole("link", { name: m.reportsTitle("en") }).click();

  const group = page.getByRole("article").filter({ hasText: m.reportsInvalid("en") });
  await expect(group.getByText("Just a meme")).toBeVisible();
  await group.getByRole("textbox", { name: m.reportsTakeDownReason("en") }).fill("Not a door");
  await expect(page).toPassAxe();
  await group.getByRole("button", { name: m.reportsTakeDown("en") }).click();

  await expect(
    page.getByRole("status").filter({ hasText: m.reportsTakenDown("en") }),
  ).toBeVisible();
  await expect(group).toHaveCount(0);
});
