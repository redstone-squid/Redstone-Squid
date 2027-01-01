import * as m from "@/locales/messages.gen";
import { expect, test } from "@tests/support/test";

// Catches a renderer that the production CSP blocks (its workers and WebAssembly), which the
// shared fixture reports as console errors, or that never draws the schematic.
test("a schematic opens in 3D and runs under the production policy", async ({ page }) => {
  test.setTimeout(90_000);
  // The workbench has no API, and Minecraft's own textures cannot be committed.
  await page.route("**/v1/schematic-resource-pack", (route) =>
    route.fulfill({
      path: "tests/fixtures/resource-pack.zip",
      contentType: "application/zip",
    }),
  );
  await page.goto("/design-system/buildpage#schematicviewer");
  const story = page.locator("#schematicviewer");
  await story.getByRole("button", { name: m.schematicViewerOpen("en") }).click();
  await expect(story.getByText(m.schematicViewerHelp("en"))).toBeVisible({ timeout: 60_000 });
  const view = story.getByRole("application", {
    name: m.schematicViewerLabel({ title: "Copper Bolt 5×5" }, "en"),
  });
  await expect(view).toBeFocused();
  await view.screenshot({ path: test.info().outputPath("schematic-viewer.png") });

  await story.getByRole("button", { name: m.simulationStart("en") }).click();
  await story.getByRole("button", { name: m.simulationFlipLever("en") }).click({ timeout: 30_000 });
  await story.getByRole("button", { name: m.simulationPause("en") }).click();
  await view.screenshot({ path: test.info().outputPath("simulation.png") });
  await story.getByRole("button", { name: m.simulationReplay("en") }).click();
  await expect(story.getByRole("button", { name: m.simulationPause("en") })).toBeVisible();
  await story.screenshot({ path: test.info().outputPath("replay.png") });
});
