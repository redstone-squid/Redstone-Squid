import type { Page } from "@playwright/test";
import * as m from "@/locales/messages.gen";
import { shareSessionWithIslands, signInAs } from "@tests/support/session";
import { expect, test } from "@tests/support/test";

const name = (title: string) => ({ name: title, exact: true });

/** Create a collection from the collections page; it opens in edit mode. */
async function createCollection(page: Page, title: string, visibility = m.collectionPrivate("en")) {
  await page.goto("/me/collections");
  await page.getByRole("link", { name: m.collectionsNew("en") }).click();
  await page.getByRole("textbox", { name: m.collectionTitle("en") }).fill(title);
  await page.getByRole("radio", { name: new RegExp(`^${visibility}`) }).check();
  await page.getByRole("button", { name: m.collectionsCreate("en") }).click();
  await expect(page).toHaveURL(/\/collections\/[\da-f-]+\?edit=1$/);
}

/** Add a build to the named collections through the form pages without JavaScript use. */
async function addBuild(page: Page, id: number, titles: string[]) {
  await page.goto(`/collections/add?build=${id}&return=/builds/${id}`);
  for (const title of titles) await page.getByRole("checkbox", { name: new RegExp(title) }).check();
  await page.getByRole("button", { name: m.collectionsSave("en") }).click();
  await expect(page).toHaveURL(`/builds/${id}`);
}

test("anonymous visitors sign in before adding to a collection", async ({ page }) => {
  await page.goto("/builds/1");
  await page.getByRole("button", { name: m.buildMore("en") }).click();
  await page.getByRole("link", { name: m.collectionsAddAction("en") }).click();
  await expect(page).toHaveURL(/\/sign-in\?redirect_to=/);
});

test.describe("signed in", () => {
  test.beforeEach(async ({ context, page }) => {
    await signInAs(context, "member");
    await shareSessionWithIslands(page, "member");
  });

  test("lists favourites first and opens a new collection to edit", async ({ page }) => {
    await page.goto("/me/collections");
    const cards = page.getByRole("main").getByRole("listitem");
    await expect(cards.first()).toContainText(m.favouritesTitle("en"));
    await expect(page.getByText(m.collectionsEmpty("en"))).toBeVisible();
    await expect(page).toPassAxe();

    await createCollection(page, "Compact doors");
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("Compact doors");
    await expect(page.getByText(m.collectionEmpty("en"))).toBeVisible();
    await page.goto("/me/collections");
    await expect(cards.nth(1)).toContainText("Compact doors");
  });

  test("adds a build from the picker at once, and creates a collection holding it", async ({
    page,
  }) => {
    await createCollection(page, "Compact doors");
    await page.goto("/builds/1");
    await page.getByRole("button", { name: m.buildMore("en") }).click();
    await page.getByRole("link", { name: m.collectionsAddAction("en") }).click();
    const dialog = page.getByRole("dialog", { name: m.collectionsAdd("en") });
    const compact = dialog.getByRole("checkbox", { name: /Compact doors/ });
    await compact.check();
    await expect(compact).toBeChecked();
    await expect(compact).toBeEnabled();
    await dialog.getByRole("textbox", { name: m.collectionsNewOr("en") }).fill("To try");
    await dialog.getByRole("button", { name: m.collectionsCreateShort("en") }).click();
    await expect(dialog.getByRole("checkbox", { name: /To try/ })).toBeChecked();
    await expect(page).toPassAxe();

    await page.keyboard.press("Escape");
    await expect(page.getByRole("button", { name: m.buildMore("en") })).toBeFocused();
    await page.reload();
    await page.getByRole("button", { name: m.buildMore("en") }).click();
    await page.getByRole("link", { name: m.collectionsAddAction("en") }).click();
    await dialog.getByRole("checkbox", { name: /To try/ }).uncheck();
    await expect(dialog.getByRole("checkbox", { name: /To try/ })).not.toBeChecked();
    await expect(dialog.getByRole("checkbox", { name: /Compact doors/ })).toBeChecked();
  });

  test("adds a build and a new collection in one save without JavaScript", async ({ page }) => {
    await createCollection(page, "Compact doors");
    await page.goto("/collections/add?build=1&return=/builds/1");
    await expect(page).toPassAxe();
    await page.getByRole("checkbox", { name: /Compact doors/ }).check();
    await page.getByRole("textbox", { name: m.collectionsNewOr("en") }).fill("To try");
    await page.getByRole("button", { name: m.collectionsSave("en") }).click();
    await expect(page).toHaveURL("/builds/1");

    await page.goto("/me/collections");
    for (const title of ["Compact doors", "To try"]) {
      await page.getByRole("link", name(title)).click();
      await expect(page.getByRole("link", { name: /Copper Bolt 5×5/ }).first()).toBeVisible();
      await page.goBack();
    }

    // Unchecking takes the build out again.
    await page.goto("/collections/add?build=1&return=/builds/1");
    await page.getByRole("checkbox", { name: /To try/ }).uncheck();
    await page.getByRole("button", { name: m.collectionsSave("en") }).click();
    await page.goto("/me/collections");
    await page.getByRole("link", name("To try")).click();
    await expect(page.getByText(m.collectionEmpty("en"))).toBeVisible();
  });

  test.describe("expired editor", () => {
    test.use({ expectedStatuses: [401] });

    test("offers to sign in again and return to editing", async ({ page }) => {
      await createCollection(page, "Doors");
      const edit = new URL(page.url());
      await page.route("**/v1/auth/csrf", (route) =>
        route.continue({
          headers: {
            ...route.request().headers(),
            "x-fixture-cookie": "__Host-squid_session=expired",
          },
        }),
      );
      const title = page.getByRole("textbox", { name: m.collectionTitle("en") });
      await expect(page.locator("astro-island[ssr]").filter({ has: title })).toHaveCount(0);
      await title.fill("Doors to try");
      await page.getByRole("button", { name: m.collectionSave("en") }).click();
      const notice = page.getByRole("alert");
      await expect(notice).toContainText(m.errorSignedOut("en"));
      await expect(notice.getByRole("link", { name: m.signInTitle("en") })).toHaveAttribute(
        "href",
        `/sign-in?redirect_to=${encodeURIComponent(edit.pathname + edit.search)}&reauth=1`,
      );
      await expect(title).toHaveValue("Doors to try");
    });
  });

  test("saves a note while reordering and puts a removed entry back", async ({ page }) => {
    await createCollection(page, "Doors");
    await addBuild(page, 1, ["Doors"]);
    await addBuild(page, 2, ["Doors"]);
    await page.goto("/me/collections");
    await page.getByRole("link", name("Doors")).click();
    await page.getByRole("link", { name: m.collectionEdit("en") }).click();
    const entries = page.getByRole("list", { name: "Doors" }).getByRole("listitem");
    await expect(entries).toHaveCount(2);
    await expect(page).toPassAxe();

    // Clicking the move button blurs the note and starts its autosave. Hold that request
    // open while the move is submitted so both edits must use their own revision.
    const noteCanSave = Promise.withResolvers<undefined>();
    await page.route("**/entries/*/note", async (route) => {
      await noteCanSave.promise;
      await route.fallback();
    });
    const note = entries.first().getByRole("textbox", { name: m.collectionNote("en") });
    await expect(page.locator("astro-island[ssr]").filter({ has: note })).toHaveCount(0);
    await note.fill("Fastest.");
    await entries
      .first()
      .getByRole("button", { name: /^Move .+ down$/ })
      .click();
    noteCanSave.resolve(undefined);
    await expect(entries.nth(1)).toContainText("Copper Bolt 5×5");
    await expect(entries.nth(1).getByRole("textbox", { name: m.collectionNote("en") })).toHaveValue(
      "Fastest.",
    );

    await entries
      .first()
      .getByRole("button", { name: /^Remove/ })
      .click();
    await expect(entries).toHaveCount(1);
    await expect(page.getByRole("status").filter({ hasText: "Observerless Iris" })).toBeVisible();
    await page.getByRole("button", { name: m.commonUndo("en") }).click();
    await expect(entries).toHaveCount(2);
    await expect(entries.first()).toContainText("Observerless Iris");

    // Dragging Copper Bolt onto Observerless Iris puts it first again.
    // A tall viewport keeps both rows on screen: scrolling mid-drag would cancel it.
    await page.setViewportSize({ width: 1280, height: 2000 });
    await entries.nth(1).locator("[draggable=true]").hover();
    await page.mouse.down();
    const first = await entries.first().boundingBox();
    await page.mouse.move((first?.x ?? 0) + 40, (first?.y ?? 0) + 20, { steps: 10 });
    await page.mouse.up();
    await expect(entries.first()).toContainText("Copper Bolt 5×5");
    await page.reload();
    await expect(entries.first()).toContainText("Copper Bolt 5×5");

    await page.getByRole("link", { name: m.collectionDone("en") }).click();
    await expect(page.getByText("Fastest.")).toBeVisible();
  });

  test("shows a public collection on the profile and to visitors, then deletes it", async ({
    page,
    browser,
  }) => {
    await createCollection(page, "Showcase", m.collectionPublic("en"));
    const address = page.url().replace("?edit=1", "");
    await page.goto("/creators/00000000-0000-4000-8000-000000000007");
    await expect(page.getByRole("link", name("Showcase"))).toBeVisible();

    const visitor = await browser.newPage();
    await visitor.goto(address);
    await expect(visitor.getByRole("heading", { level: 1 })).toHaveText("Showcase");
    await expect(visitor.getByRole("link", { name: m.collectionEdit("en") })).toHaveCount(0);
    await expect(visitor.getByRole("button", { name: m.collectionShare("en") })).toBeVisible();
    await visitor.close();

    await page.goto(address);
    await page.getByRole("link", { name: m.collectionEdit("en") }).click();
    await page.getByRole("link", { name: m.collectionDelete("en") }).click();
    await page.getByRole("button", { name: m.collectionDelete("en") }).click();
    await expect(page).toHaveURL("/me/collections");
    await expect(page.getByText(m.collectionsEmpty("en"))).toBeVisible();
  });

  test("keeps a private collection from everyone else", async ({ page, browser }) => {
    await createCollection(page, "Secret");
    const address = page.url().replace("?edit=1", "");
    const visitor = await browser.newPage();
    const response = await visitor.goto(address);
    expect(response?.status()).toBe(404);
    await visitor.close();
  });
});
