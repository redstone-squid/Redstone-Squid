import * as m from "@/locales/messages.gen";
import { signInAs } from "@tests/support/session";
import { expect, openNavigation, openReviewQueue, test } from "@tests/support/test";

test.use({ reducedMotion: "reduce" });

test("a moderator opens a case waiting on staff, takes a meme down and maps a misspelled tag", async ({
  context,
  page,
}) => {
  await signInAs(context, "moderator");
  await page.goto("/");
  await openNavigation(page, "en");
  await page.getByRole("button", { name: "Lamp Keeper" }).click();
  await page.getByRole("link", { name: m.submissionReviewQueue("en") }).click();
  await openReviewQueue(page, m.reviewTabCases("en"));
  await expect(page.getByRole("link", { name: "Copper Bolt 5×5" })).toHaveAttribute(
    "href",
    "/submissions/00000000-0000-4000-8000-000000000031",
  );
  await openReviewQueue(page, m.reportsTitle("en"));

  const group = page.getByRole("article").filter({ hasText: m.reportsInvalid("en") });
  await expect(group.getByText("Just a meme")).toBeVisible();
  await group.getByText(m.reportsTakeDownOpen("en")).click();
  await group.getByRole("textbox", { name: m.reportsTakeDownReason("en") }).fill("Not a door");
  await expect(page).toPassAxe();
  await group.getByRole("button", { name: m.reportsTakeDown("en"), exact: true }).click();

  await expect(
    page.getByRole("status").filter({ hasText: m.reportsTakenDown("en") }),
  ).toBeVisible();
  await expect(group).toHaveCount(0);

  await openReviewQueue(page, m.reviewTabTags("en"));
  const map = m.reviewTagMapNamed({ tag: "Full Seamless" }, "en");
  await page.getByRole("button", { name: map }).click();
  await expect(
    page
      .getByRole("status")
      .filter({ hasText: m.reviewTagMappedNamed({ tag: "Full Seamless" }, "en") }),
  ).toBeVisible();
});
