import { existsSync, globSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { render, screen, within } from "@testing-library/svelte";
import userEvent from "@testing-library/user-event";
import type { Component } from "svelte";
import { describe, expect, it } from "vitest";
import * as m from "@/locales/messages-workbench.gen";
import { workbench } from "@/workbench/appearance";
import DraftDialog from "@/workbench/DraftDialog.svelte";
import Foundations from "@/workbench/Foundations.svelte";
import { GROUPS, isGroup } from "@/workbench/groups";
import FeedbackStories from "@/workbench/stories/FeedbackStories.svelte";
import FilteringStories from "@/workbench/stories/FilteringStories.svelte";

// Building blocks of other components, with no use on their own.
const INTERNAL = new Set([
  "actions/ButtonBase",
  "chart/PlotFocus",
  "forms/ApproximateToggle",
  "forms/FieldFrame",
  "forms/FieldHelp",
  "forms/CharacterCount",
  "overlays/AnchoredPanel",
  "overlays/ModalFrame",
]);

// Whole pages and their page-specific sections. The site shows these with fixture data
// (`bun run dev:fixtures`), where a story would only repeat the parts it is made of.
const PAGES = new Set([
  "account/SignInPanel",
  "catalogue/builds/BuildBrowser",
  "catalogue/builds/BuildFilters",
  "catalogue/builds/BuildsPage",
  "catalogue/builds/FavouriteBuilds",
  "catalogue/builds/ReportKindField",
  "catalogue/builds/SimilarBuilds",
  "catalogue/collections/AddToCollection",
  "catalogue/collections/CollectionPage",
  "catalogue/collections/CollectionSettingsForm",
  "catalogue/collections/MyCollections",
  "catalogue/creators/CreatorBuilds",
  "catalogue/creators/CreatorProfile",
  "catalogue/creators/CreatorRecords",
  "catalogue/creators/CreatorHistory",
  "catalogue/creators/CreatorSuggest",
  "catalogue/creators/CreditSuggest",
  "catalogue/creators/CreditedName",
  "catalogue/creators/HandleFields",
  "catalogue/creators/HandleList",
  "catalogue/creators/ManagedHandles",
  "catalogue/creators/PersonField",
  "catalogue/creators/SourceField",
  "catalogue/creators/SuggestionContent",
  "catalogue/filters/CatalogueFilterFields",
  "catalogue/filters/SavedFilterForm",
  "catalogue/filters/SavedFilterList",
  "catalogue/records/OpeningRecordDetail",
  "catalogue/records/RecordChanges",
  "catalogue/records/RecordDetail",
  "catalogue/records/RecordFilters",
  "catalogue/records/RecordOverview",
  "catalogue/records/RecordReleases",
  "catalogue/records/RecordsPage",
  "catalogue/records/MultiSizeRecord",
  "catalogue/search/SearchPage",
  "catalogue/tags/CommunityTags",
  "catalogue/tags/PatternGallery",
  "catalogue/tags/RestrictionRulebook",
  "catalogue/tags/TagPage",
  "submissions/DraftFacts",
  "submissions/SubmissionEditor",
  "settings/AccountSettings",
  "settings/AppsAndDevices",
  "settings/ConfirmAction",
  "settings/Connections",
  "settings/NotificationSettings",
  "settings/Preferences",
  "settings/ProfileForm",
  "settings/Servers",
  "settings/SignIns",
  // These load from the API or a third party as soon as they open.
  "catalogue/HumanCheck",
  "catalogue/records/PendingRecords",
  "catalogue/records/RecordSizes",
  "catalogue/collections/CollectionPicker",
  "catalogue/search/QuickSearchDialog",
  "catalogue/search/QuickSearchPanel",
  "catalogue/search/QuickSearchResults",
  "catalogue/search/ShortcutHelp",
  "notifications/NotificationPanel",
]);

const read = (path: string) => readFileSync(path, "utf8");

/** The Svelte components `path` imports, as paths from `src/`. */
const imports = (path: string) =>
  read(path)
    .matchAll(/(?:from |import\()"(@|\.)\/([^"]+\.svelte)"/g)
    .map(([, root, target = ""]) =>
      root === "@" ? target : join(dirname(path), target).replace(/^src\//, ""),
    )
    // A `.svelte.ts` module is imported without its extension.
    .filter((target) => existsSync(`src/${target}`))
    .toArray();

describe("workbench", () => {
  it("has a story for every src/ui component", () => {
    const components = globSync("src/ui/**/*.svelte")
      .map((path) => path.replace(/^src\/ui\//, "").replace(/\.svelte$/, ""))
      .filter((source) => !INTERNAL.has(source));
    const stories = globSync("src/workbench/stories/*.svelte").map(read).join("\n");
    const covered = new Set(stories.matchAll(/source="([^"]+)"/g).map(([, source]) => source));
    expect(components.filter((source) => !covered.has(source))).toEqual([]);
  });

  it("shows every feature component, on its own or inside another, except whole pages", () => {
    // Expand from the stories through imports, stopping at pages. A set visits what is added
    // while iterating.
    const isPage = (source: string) =>
      // The parts of `CatalogueFilterFields`.
      source.startsWith("features/catalogue/filters/bar/") ||
      PAGES.has(source.replace(/^features\//, "").replace(/\.svelte$/, ""));
    const shown = new Set(
      globSync("src/workbench/stories/*.svelte").flatMap((path) => imports(path)),
    );
    for (const source of shown)
      if (!isPage(source)) for (const part of imports(`src/${source}`)) shown.add(part);
    const missing = globSync("src/features/**/*.svelte")
      .map((path) => path.replace(/^src\//, ""))
      .filter((source) => !shown.has(source) && !isPage(source));
    expect(missing).toEqual([]);
    expect([...PAGES].filter((page) => !existsSync(`src/features/${page}.svelte`))).toEqual([]);
  });

  const stories = import.meta.glob<Component>("@/workbench/stories/*Stories.svelte", {
    eager: true,
    import: "default",
  });

  it("has a stories component for every group", () => {
    const files = Object.keys(stories).map((path) =>
      path
        .replace(/^.*\//, "")
        .replace(/Stories\.svelte$/, "")
        .toLowerCase(),
    );
    expect(files.toSorted()).toEqual(Object.keys(GROUPS).toSorted());
    expect(isGroup("forms")).toBe(true);
    expect(isGroup("media")).toBe(false);
    expect(isGroup(undefined)).toBe(false);
  });

  it.each(Object.entries(stories).filter(([path]) => !path.includes("Filtering")))(
    "renders %s",
    (_path, Stories) => {
      const { container } = render(Stories);
      expect(container.querySelectorAll("section[id]").length).toBeGreaterThan(0);
    },
  );

  it("renders the filters with a localized search action", () => {
    const forms = workbench.filterForms({
      url: new URL("https://example.test/design-system/filtering"),
      locals: { theme: undefined, contrast: undefined },
    });
    const { container } = render(FilteringStories, { forms });
    expect(container.querySelector("search form")).toHaveAttribute(
      "action",
      "/design-system/filtering",
    );
  });

  it("renders the foundations", () => {
    render(Foundations);
    expect(screen.getByRole("region", { name: m.workbenchFoundations() })).toHaveTextContent(
      "--line-strong",
    );
  });

  it("keeps interactive stories working after hydration", async () => {
    const user = userEvent.setup();
    render(FeedbackStories);
    const flush = screen.getByRole("button", { name: "Flush" });
    await user.click(flush);
    expect(flush).toHaveAttribute("aria-pressed", "false");
    await user.click(screen.getByRole("button", { name: "Remove flush" }));
    expect(screen.queryByRole("button", { name: "Remove flush" })).not.toBeInTheDocument();
  });

  it("clears the saved status when the draft title changes", async () => {
    const user = userEvent.setup();
    render(DraftDialog);
    await user.click(screen.getByRole("button", { name: m.workbenchNewDraft() }));
    const dialog = within(await screen.findByRole("dialog"));
    const title = dialog.getByRole("textbox", { name: m.workbenchBuildTitle() });
    const status = dialog.getByRole("status");
    await user.click(dialog.getByRole("button", { name: m.workbenchSaveDraft() }));
    expect(status).toHaveTextContent(m.workbenchCheckTheHighlightedField());
    await user.type(title, "Copper Bolt");
    await user.click(dialog.getByRole("button", { name: m.workbenchSaveDraft() }));
    expect(status).toHaveTextContent(m.workbenchExampleDraftSaved());
    await user.type(title, " revised");
    expect(status).toHaveTextContent(/^$/);
  });
});
