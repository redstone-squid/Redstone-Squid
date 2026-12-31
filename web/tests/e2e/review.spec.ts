import * as m from "@/locales/messages.gen";
import * as workspace from "@/locales/messages-workspace.gen";
import { shareSessionWithIslands, signInAs } from "@tests/support/session";
import { expect, openNavigation, openReviewQueue, test } from "@tests/support/test";

test.use({ reducedMotion: "reduce" });

test("a moderator corrects and approves a submission, takes a meme down and maps a misspelled tag", async ({
  context,
  page,
}) => {
  await signInAs(context, "moderator");
  await shareSessionWithIslands(page, "moderator");
  await page.goto("/");
  await openNavigation(page, "en");
  await page.getByRole("button", { name: "Lamp Keeper" }).click();
  await page.getByRole("link", { name: m.submissionReviewQueue("en") }).click();
  // A fact opens where it is read, and nothing is sent until it is saved.
  const description = page.getByRole("button", {
    name: m.draftFactEdit({ fact: "Description" }, "en"),
  });
  await expect(page.locator("astro-island[ssr]").filter({ has: description })).toHaveCount(0);
  await description.click();
  await page.getByRole("textbox", { name: "Description" }).fill("Opens with a lever.");
  await expect(page).toPassAxe();
  await page.getByRole("button", { name: m.draftFactDone({ fact: "Description" }, "en") }).click();
  await expect(page.getByText(m.reviewUnsaved({ edits: "Description" }, "en"))).toBeVisible();
  await expect(
    page.getByRole("button", { name: m.submissionDecideReject("en"), exact: true }),
  ).toBeHidden();
  const approve = page.waitForRequest(
    (request) => request.method() === "POST" && request.url().includes("/review/submissions"),
  );
  await page.getByRole("button", { name: m.reviewSaveApprove("en") }).click();
  const approved = (await approve).postData();
  // The approval is for the build as just saved.
  expect(approved).toMatch(/name="revision"\s+2\s/);
  expect(approved).toContain("00000000-0000-4000-8000-000000000031");
  await expect(
    page.getByRole("status").filter({ hasText: m.reviewDoneApproved("en") }),
  ).toBeVisible();
  // The next submission opens in its place.
  await expect(page.getByText("Measured again in game")).toBeVisible();
  await page.getByRole("link", { name: m.reviewListHide("en") }).click();
  await expect(page.getByRole("list", { name: m.reviewTabSubmissions("en") })).toHaveCount(0);
  // An edited build-log post is in the same queue.
  await page.getByRole("link", { name: m.commonNext("en"), exact: true }).click();
  await expect(page).toPassAxe();
  await page.getByRole("button", { name: m.reviewLogEditApply("en") }).click();
  await expect(
    page.getByRole("status").filter({ hasText: m.reviewLogEditApplied("en") }),
  ).toBeVisible();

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
