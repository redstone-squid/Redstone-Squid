import * as m from "@/locales/messages.gen";
import { shareSessionWithIslands, signInAs } from "@tests/support/session";
import { expect, test } from "@tests/support/test";

// The member's fixture inbox holds an unread record notification and a read acceptance. The
// bell's panel is an island that reads the inbox from the API, so tests that open it share the
// session with islands.
const bell = (count: number, locale: "en" | "zh-CN" = "en") => ({
  name: m.notificationsBell({ count }, locale),
  exact: true,
});

test("the bell stays in the narrow header and opens the newest notification", async ({
  page,
  context,
}) => {
  await signInAs(context, "member");
  await shareSessionWithIslands(page, "member");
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

test("the panel marks everything read in place", async ({ page, context }) => {
  await signInAs(context, "member");
  await shareSessionWithIslands(page, "member");
  await page.goto("/builds/2");
  const header = page.getByRole("banner");
  await header.getByRole("button", bell(1)).click();
  const panel = header.getByRole("list", { name: m.notificationsRecent("en") });
  await panel.getByRole("button", { name: m.notificationsMarkRead("en") }).click();
  await expect(header.getByRole("button", bell(0))).toBeVisible();
  await panel
    .getByRole("button", { name: m.notificationsMarkUnread("en") })
    .first()
    .click();
  await expect(header.getByRole("button", bell(1))).toBeVisible();

  await header.getByRole("button", { name: m.notificationsMarkAllRead("en") }).click();
  await expect(header.getByRole("button", bell(0))).toBeVisible();
  await expect(panel.getByRole("button", { name: m.notificationsMarkRead("en") })).toHaveCount(0);
  await expect(page).toHaveURL("/builds/2");
});

test("the inbox filters unread and marks each notification in place", async ({ page, context }) => {
  await signInAs(context, "member");
  await page.goto("/zh-cn/notifications?unread=1");
  const main = page.getByRole("main");
  await expect(main.getByRole("heading", { level: 1 })).toHaveText(m.notificationsTitle("zh-CN"));
  const inbox = main.getByRole("list", { name: m.notificationsTitle("zh-CN") });
  await expect(inbox.getByRole("listitem")).toHaveCount(1);

  await inbox.getByRole("button", { name: m.notificationsMarkRead("zh-CN") }).click();
  await expect(
    inbox.getByRole("button", { name: m.notificationsMarkUnread("zh-CN") }),
  ).toBeVisible();
  await expect(page.getByRole("banner").getByRole("button", bell(0, "zh-CN"))).toBeVisible();
  await page.reload();
  await expect(main.getByText(m.notificationsEmptyUnread("zh-CN"))).toBeVisible();

  await main.getByRole("link", { name: m.notificationsFilterAll("zh-CN") }).click();
  await inbox
    .getByRole("button", { name: m.notificationsMarkUnread("zh-CN") })
    .first()
    .click();
  await expect(inbox.getByRole("button", { name: m.notificationsMarkRead("zh-CN") })).toHaveCount(
    1,
  );
  await expect(page.getByRole("banner").getByRole("button", bell(1, "zh-CN"))).toBeVisible();
  await expect(page).toPassAxe();
});

test("opening a notification in a new tab shows it read", async ({ page, context }) => {
  await signInAs(context, "member");
  await page.goto("/notifications");
  const inbox = page.getByRole("main").getByRole("list", { name: m.notificationsTitle("en") });
  const opened = context.waitForEvent("page");
  await inbox
    .getByRole("link", { name: m.notificationsRecordGained({ count: 1 }, "en") })
    .click({ modifiers: ["ControlOrMeta"] });
  await expect(await opened).toHaveURL("/builds/1");
  await expect(inbox.getByRole("button", { name: m.notificationsMarkRead("en") })).toHaveCount(0);
  await page.reload();
  await expect(inbox.getByRole("button", { name: m.notificationsMarkRead("en") })).toHaveCount(0);
});

test("dismissing clears a notification from the inbox and the panel", async ({ page, context }) => {
  await signInAs(context, "member");
  await shareSessionWithIslands(page, "member");
  await page.goto("/notifications");
  const main = page.getByRole("main");
  const inbox = main.getByRole("list", { name: m.notificationsTitle("en") });
  await inbox
    .getByRole("button", { name: m.notificationsDismiss("en") })
    .last()
    .click();
  await expect(inbox.getByRole("listitem")).toHaveCount(1);
  await page.reload();
  await expect(inbox.getByRole("listitem")).toHaveCount(1);

  const header = page.getByRole("banner");
  await header.getByRole("button", bell(1)).click();
  const panel = header.getByRole("list", { name: m.notificationsRecent("en") });
  await panel.getByRole("button", { name: m.notificationsDismiss("en") }).click();
  await expect(header.getByText(m.notificationsEmpty("en"))).toBeVisible();
  await expect(header.getByRole("button", bell(0))).toBeVisible();
  await expect(page).toHaveURL("/notifications");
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
