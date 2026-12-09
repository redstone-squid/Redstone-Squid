import type { Page } from "@playwright/test";
import * as m from "@/locales/messages.gen";
import { signInAs } from "@tests/support/session";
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

/** Add a build to the named collections from its page, through More. */
async function addBuild(page: Page, id: number, titles: string[]) {
  await page.goto(`/builds/${id}`);
  await page.getByRole("button", { name: m.buildMore("en") }).click();
  await page.getByRole("link", { name: m.collectionsAddAction("en") }).click();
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
  test.beforeEach(async ({ context }) => {
    await signInAs(context, "member");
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

  test("adds a build from its page and a new collection in one save", async ({ page }) => {
    await createCollection(page, "Compact doors");
    await page.goto("/builds/1");
    await page.getByRole("button", { name: m.buildMore("en") }).click();
    await page.getByRole("link", { name: m.collectionsAddAction("en") }).click();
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
    await page.goto("/builds/1");
    await page.getByRole("button", { name: m.buildMore("en") }).click();
    await page.getByRole("link", { name: m.collectionsAddAction("en") }).click();
    await page.getByRole("checkbox", { name: /To try/ }).uncheck();
    await page.getByRole("button", { name: m.collectionsSave("en") }).click();
    await page.goto("/me/collections");
    await page.getByRole("link", name("To try")).click();
    await expect(page.getByText(m.collectionEmpty("en"))).toBeVisible();
  });

  test("writes notes, reorders, and puts a removed entry back", async ({ page }) => {
    await createCollection(page, "Doors");
    await addBuild(page, 1, ["Doors"]);
    await addBuild(page, 2, ["Doors"]);
    await page.goto("/me/collections");
    await page.getByRole("link", name("Doors")).click();
    await page.getByRole("link", { name: m.collectionEdit("en") }).click();
    const entries = page.getByRole("list", { name: "Doors" }).getByRole("listitem");
    await expect(entries).toHaveCount(2);
    await expect(page).toPassAxe();

    await entries
      .first()
      .getByRole("textbox", { name: m.collectionNote("en") })
      .fill("Fastest.");
    await entries
      .first()
      .getByRole("button", { name: m.collectionNoteSave("en") })
      .click();
    await expect(entries.first().getByRole("textbox")).toHaveValue("Fastest.");

    // Copper Bolt goes below Observerless Iris, keeping its note.
    await entries
      .first()
      .getByRole("button", { name: /^Move .+ down$/ })
      .click();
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
    await visitor.close();

    await page.goto(address);
    await page.getByRole("button", { name: m.buildMore("en") }).click();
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
