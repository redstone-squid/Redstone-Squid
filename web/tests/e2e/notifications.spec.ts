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
