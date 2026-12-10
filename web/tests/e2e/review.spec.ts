import * as m from "@/locales/messages.gen";
import { signInAs } from "@tests/support/session";
import { expect, openNavigation, test } from "@tests/support/test";

test.use({ reducedMotion: "reduce" });

test("a moderator opens the review queue on the oldest queue with work and takes a meme down", async ({
  context,
  page,
}) => {
  await signInAs(context, "moderator");
  await page.goto("/");
  await openNavigation(page, "en");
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
  await group.getByRole("textbox", { name: m.reportsTakeDownReason("en") }).fill("Not a door");
  await expect(page).toPassAxe();
  await group.getByRole("button", { name: m.reportsTakeDown("en") }).click();

  await expect(
    page.getByRole("status").filter({ hasText: m.reportsTakenDown("en") }),
  ).toBeVisible();
  await expect(group).toHaveCount(0);
});

test("a moderator compares a record report with the record's holder and marks it fixed", async ({
  context,
  page,
}) => {
  await signInAs(context, "moderator");
  await page.goto("/review?tab=reports");
  const group = page
    .getByRole("article")
    .filter({ hasText: m.reportsBetterBuild({ count: 1 }, "en") });
  await expect(
    group.getByRole("link", {
      name: "Fastest Smallest Observerless 5×5 seamless door (Directional)",
    }),
  ).toHaveAttribute(
    "href",
    "/records/java/11-fastest-smallest-observerless-5-5-seamless-door-directional",
  );
  await expect(group.getByText(m.reportsHeldBy({ build: "Thunderbolt" }, "en"))).toBeVisible();
  await expect(group.getByText("A 4-tick version on my server")).toBeVisible();
  await group.getByRole("button", { name: m.reportsFixed("en") }).click();

  await expect(
    page.getByRole("status").filter({ hasText: m.reportsFixedDone("en") }),
  ).toBeVisible();
  await expect(group).toHaveCount(0);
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
  await openNavigation(page, "en");
  await page.getByRole("button", { name: "Copper Fan" }).click();
  await expect(page.getByRole("link", { name: m.submissionReviewQueue("en") })).toHaveCount(0);
});

test("a moderator reads a submitted build from the queue and votes on it", async ({
  context,
  page,
}) => {
  await signInAs(context, "moderator");
  await page.goto("/review");
  await page.getByRole("main").getByRole("link", { name: "Copper Bolt 5×5" }).click();
  await expect(page).toHaveURL(/\/submissions\/00000000-0000-4000-8000-000000000031$/);
  const main = page.getByRole("main");
  // The creator's name heads the page and the catalogue name sits under it.
  await expect(main.getByRole("heading", { level: 1 })).toContainText("Thunderbolt");
  await expect(main.getByText("Copper Bolt 5×5", { exact: true })).toBeVisible();
  await expect(main.getByText(m.creatorClaimPending("en"), { exact: true })).toBeVisible();
  // Nobody can report a build before it is approved.
  await expect(main.getByRole("button", { name: m.buildMore("en") })).toHaveCount(0);
  const review = main.getByRole("region", { name: m.submissionReviewTitle("en") });
  await expect(
    review.getByRole("button", { name: m.submissionApprove("en"), exact: true }),
  ).toBeVisible();
  await expect(review.getByRole("button", { name: m.submissionDecideReject("en") })).toBeVisible();
  await expect(page).toPassAxe();
});
