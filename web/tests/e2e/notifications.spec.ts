import * as m from "@/locales/messages.gen";
import { shareSessionWithIslands, signInAs } from "@tests/support/session";
import { expect, test } from "@tests/support/test";

test("marking all notifications read clears the unread inbox", async ({ page, context }) => {
  await signInAs(context, "member");
  await shareSessionWithIslands(page, "member");
  await page.goto("/builds/2");
  const header = page.getByRole("banner");
  await header.getByRole("button", { name: m.notificationsBell({ count: 1 }, "en") }).click();
  await header.getByRole("button", { name: m.notificationsMarkAllRead("en") }).click();
  await expect(
    header.getByRole("button", { name: m.notificationsBell({ count: 0 }, "en") }),
  ).toBeVisible();

  await page.goto("/notifications?unread=1");
  await expect(page.getByRole("main").getByText(m.notificationsEmptyUnread("en"))).toBeVisible();
});
