import * as m from "@/locales/messages.gen";
import { signInAs } from "@tests/support/session";
import { expect, test } from "@tests/support/test";

test.use({ reducedMotion: "reduce" });

test("a moderator opens the review queue on the oldest queue with work and takes a meme down", async ({
  context,
  page,
}) => {
  await signInAs(context, "moderator");
  await page.goto("/");
  await page.getByRole("button", { name: "Lamp Keeper" }).click();
  await page.getByRole("link", { name: m.submissionReviewQueue("en") }).click();
  await expect(page).toHaveURL(/\/review$/);
  const queues = page.getByRole("navigation", { name: m.reviewQueues("en") });
  await expect(queues.getByRole("link", { name: m.reviewTabBuilds("en") })).toHaveAttribute(
    "aria-current",
    "page",
  );
  await queues.getByRole("link", { name: m.reportsTitle("en") }).click();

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
  await expect(page.getByText(m.reviewEmpty("en"))).toBeVisible();
});

test("approving a tag returns to the tags queue with a confirmation", async ({ context, page }) => {
  await signInAs(context, "moderator");
  await page.goto("/review?tab=tags");
  await page
    .getByRole("listitem")
    .filter({ hasText: "Seamless" })
    .getByRole("button", { name: m.submissionApprove("en") })
    .click();

  await expect(
    page.getByRole("status").filter({ hasText: m.reviewTagApproved("en") }),
  ).toBeVisible();
  await expect(page).toHaveURL(/tab=tags/);
});

test("members who can't read any queue don't see the review queue in their menu", async ({
  context,
  page,
}) => {
  await signInAs(context, "member");
  await page.goto("/");
  await page.getByRole("button", { name: "Copper Fan" }).click();
  await expect(page.getByRole("link", { name: m.submissionReviewQueue("en") })).toHaveCount(0);
});
