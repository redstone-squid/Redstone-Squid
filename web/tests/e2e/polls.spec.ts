import * as m from "@/locales/messages.gen";
import { signInAs } from "@tests/support/session";
import { expect, test } from "@tests/support/test";

test("a member votes in an open poll, changes their mind and withdraws", async ({
  context,
  page,
}) => {
  await page.goto("/polls");
  await page.getByRole("link", { name: "Which door should we feature next?" }).click();
  await expect(page.getByText(m.pollSignInHint("en"))).toBeVisible();

  await signInAs(context, "member");
  await page.reload();
  await page.getByRole("radio", { name: "Fastest 3×3" }).check();
  await page.getByRole("button", { name: m.pollVote("en"), exact: true }).click();
  await expect(page.getByText(`Fastest 3×3 · ${m.pollOwnOption("en")}`)).toBeVisible();
  await expect(page).toPassAxe();

  await page.getByRole("radio", { name: "5×5 hipster door" }).check();
  await page.getByRole("button", { name: m.pollChange("en") }).click();
  await expect(page.getByText(`5×5 hipster door · ${m.pollOwnOption("en")}`)).toBeVisible();

  await page.getByRole("button", { name: m.submissionWithdraw("en") }).click();
  await expect(page.getByRole("button", { name: m.pollVote("en"), exact: true })).toBeVisible();
});

test.describe("a poll that takes several choices", () => {
  test.use({ expectedStatuses: [400] });

  test("refuses an empty vote and stores every pick", async ({ context, page }) => {
    await signInAs(context, "member");
    await page.goto("/polls/4");
    const vote = page.getByRole("button", { name: m.pollVote("en"), exact: true });
    await vote.click();
    await expect(page.getByRole("alert")).toHaveText(m.pollChooseNone("en"));

    await page.getByRole("checkbox", { name: "5×5 hipster door" }).check();
    await page.getByRole("checkbox", { name: "Fastest 3×3" }).check();
    await vote.click();
    await expect(page.getByText(`5×5 hipster door · ${m.pollOwnOption("en")}`)).toBeVisible();
    await expect(page.getByText(`Fastest 3×3 · ${m.pollOwnOption("en")}`)).toBeVisible();
  });
});
