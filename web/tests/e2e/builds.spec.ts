import * as m from "@/locales/messages.gen";
import { buildKindLabel } from "@/locales/vocabulary.gen";
import { expect, test } from "@tests/support/test";
import { signInAs } from "@tests/support/session";

// Build 1 in tests/fixtures/api.ts has two displayable images.
test("pages through a build's images in the lightbox instead of leaving for the file", async ({
  page,
}) => {
  await page.goto("/builds/1");
  // Scrolling to the gallery starts hydration. Until then its link opens the image file.
  const open = page.getByRole("link", { name: m.catalogueGalleryOpen("en") });
  await open.scrollIntoViewIfNeeded();
  await expect(page.locator("astro-island[ssr]")).toHaveCount(0);
  await open.click();

  const dialog = page.getByRole("dialog", {
    name: m.catalogueGalleryPosition({ current: 1, total: 2 }, "en"),
  });
  await expect(dialog).toBeVisible();
  await dialog.getByRole("button", { name: m.commonNext("en") }).click();
  await expect(
    page.getByRole("dialog", { name: m.catalogueGalleryPosition({ current: 2, total: 2 }, "en") }),
  ).toBeVisible();
  await expect(page).toHaveURL(/\/builds\/1$/);
});

// Build 2 in tests/fixtures/api.ts has a schematic, its render, and a YouTube link.
test("leads a build's gallery with its schematic and plays YouTube links in place", async ({
  page,
}) => {
  await page.route("https://www.youtube-nocookie.com/**", (route) => route.fulfill({ body: "" }));
  await page.goto("/builds/2");
  const open3d = page.getByRole("button", { name: m.schematicViewerOpen("en") });
  await open3d.scrollIntoViewIfNeeded();
  await expect(page.locator("astro-island[ssr]")).toHaveCount(0);
  await expect(open3d).toBeVisible();

  // The render is the viewer's own preview, so the strip holds only the viewer and the video.
  const strip = page
    .getByRole("list")
    .filter({ has: page.getByRole("link", { name: m.buildVideo("en") }) });
  await expect(strip.getByRole("listitem")).toHaveCount(2);
  await strip.getByRole("link", { name: m.buildVideo("en") }).click();
  await expect(page.getByTitle(m.buildVideo("en"))).toHaveAttribute(
    "src",
    "https://www.youtube-nocookie.com/embed/8j1c4iGM3yI",
  );
  const downloads = page.getByRole("region", { name: m.buildDownloads("en") });
  await expect(downloads.getByRole("link", { name: m.buildVideo("en") })).toHaveCount(0);
});

test("links a build to the Discord message it was submitted from", async ({ page }) => {
  await page.goto("/builds/1");
  await expect(page.getByRole("link", { name: m.buildOriginalMessage("en") })).toHaveAttribute(
    "href",
    "https://discord.com/channels/4000/5000/6000",
  );
});

test("lists builds with their filters as pills that clear one filter", async ({ page }) => {
  await page.goto("/builds?kind=door&opening=3x3&tag=zero-tick");
  const kinds = page.getByRole("navigation", { name: m.buildsKind("en") });
  await expect(kinds.getByRole("link", { name: buildKindLabel("door", "en") })).toHaveAttribute(
    "aria-current",
    "page",
  );
  await expect(page.getByText(m.buildHoldsRecords({ count: 2 }, "en"))).toBeVisible();
  await expect(page.getByRole("link", { name: m.buildsSearchThese("en") })).toHaveAttribute(
    "href",
    `/search?${new URLSearchParams({ q: 'kind:door door_width:3 door_height:3 tag:"Zero tick"', scope: "builds" })}`,
  );
  await expect(page.getByRole("button", { name: `${m.buildsTags("en")} Zero tick` })).toBeVisible();
  await page
    .getByRole("link", { name: m.recordsFilterClear({ filter: m.recordsTags("en") }, "en") })
    .click();
  await expect(page).toHaveURL(/\/builds\?kind=door&opening=3x3$/);
  await expect(page).toPassAxe();
});

test("keeps a door search and its filters together when selecting a release", async ({ page }) => {
  await page.goto("/builds?kind=door&opening=nxn&creator=1&creator_match=exact");
  const search = page.getByRole("main").getByRole("searchbox", { name: m.navSearchBuilds("en") });
  await expect(page.locator("astro-island[ssr]").filter({ has: search })).toHaveCount(0);
  await search.fill("piston");
  await expect(page).toHaveURL(/q=piston/);
  await page.getByRole("button", { name: new RegExp(m.workbenchMinecraftVersion("en")) }).click();
  await page.getByRole("radio", { name: "Java 1.21", exact: true }).check();
  await expect(page).toHaveURL(/version=1/);
  const params = new URL(page.url()).searchParams;
  expect(Object.fromEntries(params)).toMatchObject({
    kind: "door",
    opening: "nxn",
    q: "piston",
    creator: "1",
    creator_match: "exact",
  });
});

test("drops blank filter fields from the address", async ({ page }) => {
  await page.goto("/zh-cn/builds?kind=door&opening=&tag=");
  await expect(page).toHaveURL(/\/zh-cn\/builds\?kind=door$/);
});

// Fetched rather than visited: browsers log a 404 document as a console error.
test("answers 404 past the last page and links back to it", async ({ request }) => {
  const response = await request.get("/builds?page=3");
  expect(response.status()).toBe(404);
  expect(await response.text()).toContain(m.buildsLastPage({ last: 1 }, "en"));
});

test.describe("signed in", () => {
  test.beforeEach(async ({ context }) => {
    await signInAs(context, "member");
  });

  test("opens the iteration form through More", async ({ page }) => {
    await page.goto("/builds/1");
    await page.getByRole("button", { name: m.buildMore("en") }).click();
    await page.getByRole("link", { name: m.buildIterationSubmit("en") }).click();
    await expect(page).toHaveURL(/\/builds\/1\/iterate$/);
    await expect(
      page.getByRole("textbox", { name: m.buildIterationQuestion({ id: 1 }, "en") }),
    ).toBeVisible();
    await expect(page).toPassAxe();
  });

  test("reports a build in the wrong category from its page", async ({ page }) => {
    await page.goto("/builds/1");
    await page.getByRole("button", { name: m.buildMore("en") }).click();
    await page.getByRole("link", { name: m.buildReport("en") }).click();
    await page.getByRole("radio", { name: m.buildReportWrongCategory("en") }).check();
    await page
      .getByRole("combobox", { name: m.buildReportCategory("en") })
      .selectOption("Extender");
    await expect(page).toPassAxe();
    await page.getByRole("button", { name: m.buildReportSend("en") }).click();
    await expect(
      page.getByRole("status").filter({ hasText: m.buildReportSent("en") }),
    ).toBeVisible();
  });

  test("adds a version result that waits for confirmation", async ({ page }) => {
    await page.goto("/builds/1");
    await expect(page.getByText(m.buildVersionsTallyFails({ count: 2 }, "en"))).toBeVisible();
    const release = page.getByRole("textbox", { name: m.buildVersionsOtherRelease("en") });
    await release.fill("1.21.5");
    await expect(page).toPassAxe();
    await page
      .locator("form", { has: release })
      .getByRole("button", { name: m.buildVersionsResultFails("en") })
      .click();
    await expect(
      page.getByRole("status").filter({ hasText: m.buildVersionsAddedPending("en") }),
    ).toBeVisible();
  });
});
