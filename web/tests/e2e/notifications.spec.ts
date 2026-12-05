import * as m from "@/locales/messages.gen";
import { signInAs } from "@tests/support/session";
import { expect, test } from "@tests/support/test";

// The member's fixture inbox holds an unread record notification and a read acceptance.
const bell = (count: number) => ({ name: m.notificationsBell({ count }, "en"), exact: true });

test("the bell stays in the narrow header and opens the newest notification", async ({
  page,
  context,
}) => {
  await signInAs(context, "member");
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/builds");
  const header = page.getByRole("banner");
  // Other actions collapse behind the menu button; the bell does not.
  await header.getByRole("button", bell(1)).click();
  const panel = header.getByRole("list", { name: m.notificationsRecent("en") });
  await expect(panel.getByRole("listitem")).toHaveCount(2);
  await expect(page).toPassAxe();

  await panel.getByRole("link", { name: m.notificationsRecordGained({ count: 1 }, "en") }).click();
  await expect(page).toHaveURL("/builds/1");
  await expect(page.getByRole("banner").getByRole("button", bell(0))).toBeVisible();
});

test("the panel marks everything read and returns to the page", async ({ page, context }) => {
  await signInAs(context, "member");
  await page.goto("/builds/2");
  const header = page.getByRole("banner");
  await header.getByRole("button", bell(1)).click();
  await header.getByRole("button", { name: m.notificationsMarkAllRead("en") }).click();
  await expect(page).toHaveURL("/builds/2");
  await expect(header.getByRole("button", bell(0))).toBeVisible();
});

test("the inbox filters unread and marks each notification", async ({ page, context }) => {
  await signInAs(context, "member");
  await page.goto("/zh-cn/notifications");
  const main = page.getByRole("main");
  await expect(main.getByRole("heading", { level: 1 })).toHaveText(m.notificationsTitle("zh-CN"));
  const inbox = main.getByRole("list", { name: m.notificationsTitle("zh-CN") });
  await expect(inbox.getByRole("listitem")).toHaveCount(2);

  await main.getByRole("link", { name: m.notificationsFilterUnread("zh-CN") }).click();
  await expect(page).toHaveURL("/zh-cn/notifications?unread=1");
  await expect(inbox.getByRole("listitem")).toHaveCount(1);
  await inbox.getByRole("button", { name: m.notificationsMarkRead("zh-CN") }).click();
  await expect(page).toHaveURL("/zh-cn/notifications?unread=1");
  await expect(main.getByText(m.notificationsEmptyUnread("zh-CN"))).toBeVisible();

  await main.getByRole("link", { name: m.notificationsFilterAll("zh-CN") }).click();
  await main
    .getByRole("button", { name: m.notificationsMarkUnread("zh-CN") })
    .first()
    .click();
  await expect(inbox.getByRole("button", { name: m.notificationsMarkRead("zh-CN") })).toHaveCount(
    1,
  );
  await expect(page).toPassAxe();
});

test("an inbox that is off says so and turns on", async ({ page, context }) => {
  await signInAs(context, "stale");
  await page.goto("/notifications");
  const main = page.getByRole("main");
  await expect(main.getByText(m.notificationsInboxOff("en"))).toBeVisible();
  await main.getByRole("button", { name: m.notificationsInboxTurnOn("en") }).click();
  await expect(main.getByText(m.notificationsInboxOff("en"))).toHaveCount(0);
});

test("the inbox needs a session", async ({ page }) => {
  await page.goto("/notifications");
  await expect(page).toHaveURL("/sign-in?redirect_to=%2Fnotifications");
});
