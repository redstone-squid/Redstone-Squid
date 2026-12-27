import * as m from "@/locales/messages.gen";
import { expect, test } from "@tests/support/test";

test("home leads with the latest record, then new builds and the smallest doors", async ({
  page,
}) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 2 })).toHaveText([
    m.homeRecordsTitle("en"),
    m.homeBuildsTitle("en"),
    m.homeDoorsTitle("en"),
  ]);
  const latest = page.getByRole("region", { name: m.homeRecordsTitle("en") });
  await latest.getByRole("listitem").getByRole("heading").getByRole("link").click();
  await expect(page).toHaveURL(/\/records\/java\/\d+-/);
});
