import * as m from "@/locales/messages.gen";
import * as workspace from "@/locales/messages-workspace.gen";
import { signInAs } from "@tests/support/session";
import { expect, openNavigation, openReviewQueue, test } from "@tests/support/test";

test.use({ reducedMotion: "reduce" });

test("a moderator corrects and approves a submission, takes a meme down and maps a misspelled tag", async ({
  context,
  page,
}) => {
  await signInAs(context, "moderator");
  await page.goto("/");
  await openNavigation(page, "en");
  await page.getByRole("button", { name: "Lamp Keeper" }).click();
  await page.getByRole("link", { name: m.submissionReviewQueue("en") }).click();
  await page.getByRole("textbox", { name: m.catalogueVolume("en"), exact: true }).fill("240");
  await expect(page).toPassAxe();
  // Enter saves the measurements; only the button approves.
  const save = page.waitForRequest((request) => request.method() === "POST");
  await page.getByRole("textbox", { name: m.catalogueVolume("en"), exact: true }).press("Enter");
  expect((await save).postData()).not.toContain("approve");
  await expect(
    page.getByRole("status").filter({ hasText: m.reviewDoneCorrected("en") }),
  ).toBeVisible();
  await page.getByRole("textbox", { name: m.catalogueVolume("en"), exact: true }).fill("250");
  const approve = page.waitForRequest((request) => request.method() === "POST");
  await page.getByRole("button", { name: m.submissionDecideApprove("en"), exact: true }).click();
  const approved = (await approve).postData();
  expect(approved).toContain("250");
  expect(approved).toContain("00000000-0000-4000-8000-000000000031");
  await expect(
    page.getByRole("status").filter({ hasText: m.reviewDoneApproved("en") }),
  ).toBeVisible();
  // The next submission opens in its place.
  await expect(page.getByText("Measured again in game")).toBeVisible();
  await page.getByRole("link", { name: m.reviewListHide("en") }).click();
  await expect(page.getByRole("list", { name: m.reviewTabSubmissions("en") })).toHaveCount(0);

  await openReviewQueue(page, m.reviewGroupCleanup("en"));
  const thunderbolt = page.getByRole("checkbox", { name: "Thunderbolt", exact: true });
  await thunderbolt.check();
  await page.getByRole("button", { name: /^2\. / }).click();
  // Each file keeps its own builds.
  await expect(thunderbolt).not.toBeChecked();
  // The second file is of another build, which starts as a copy of the first.
  await page
    .getByRole("button", { name: workspace.filesSplit("en") })
    .first()
    .click();
  await page.getByRole("checkbox", { name: workspace.filesNewBuild("en"), exact: true }).check();
  await expect(page).toPassAxe();
  const sort = page.waitForRequest((request) => request.method() === "POST");
  await page.getByRole("button", { name: workspace.workspaceSave("en") }).click();
  expect((await sort).postData()).toMatch(/name="file-first"\s+1\s/);
  await expect(
    page.getByRole("status").filter({ hasText: workspace.issueSaved("en") }),
  ).toBeVisible();
  await expect(page.getByRole("link", { name: workspace.filesNewOpen("en") })).toBeVisible();
  await page.getByRole("link", { name: m.reviewTabQuestions("en") }).click();
  await expect(page.getByText("its reply says 0.6 s").first()).toBeVisible();
  await expect(page.getByText("whether the floor counts")).toBeVisible();
  await expect(page).toPassAxe();

  await page.getByRole("link", { name: m.reviewTabNames("en") }).click();
  await expect(page).toPassAxe();
  await page.getByRole("button", { name: "Full Seamless", exact: true }).click();
  await page.getByRole("button", { name: workspace.namesSave({ count: 1 }, "en") }).click();
  await expect(
    page.getByRole("status").filter({ hasText: workspace.namesSaved("en") }),
  ).toBeVisible();

  await openReviewQueue(page, m.reviewGroupReports("en"));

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

  await openReviewQueue(page, m.reviewGroupTags("en"));
  const map = m.reviewTagMapNamed({ tag: "Full Seamless" }, "en");
  await page.getByRole("button", { name: map }).click();
  await expect(
    page
      .getByRole("status")
      .filter({ hasText: m.reviewTagMappedNamed({ tag: "Full Seamless" }, "en") }),
  ).toBeVisible();
});
