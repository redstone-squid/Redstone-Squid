import { readdir, readFile } from "node:fs/promises";
import path from "node:path";
import { gzipSync } from "node:zlib";
import { GROUPS } from "../src/workbench/groups";
import { evaluateBudgets, type BundleManifest, type EntryBudget } from "./bundle-budgets";

// Limits sit about 15% above the current sizes, so ordinary changes fit and a stray large import,
// such as a menu library in every filter bar, still fails.
const interactiveBudget = { initialKiB: 96, completeKiB: 190 };
// A workbench page hydrates every story in its group as one island, with its localized
// fixtures, so it carries a folder's worth of components that no public page combines.
const workbenchBudget = { initialKiB: 180, completeKiB: 215 };
// These groups include the full form controls, charts or both, plus localized fixtures.
const workbenchBudgets: Record<string, typeof workbenchBudget> = {
  content: { initialKiB: 190, completeKiB: 215 },
  pickers: { initialKiB: 215, completeKiB: 215 },
  chart: { initialKiB: 220, completeKiB: 270 },
  filtering: { initialKiB: 215, completeKiB: 215 },
  builds: { initialKiB: 210, completeKiB: 215 },
  buildpage: { initialKiB: 220, completeKiB: 250 },
  records: { initialKiB: 215, completeKiB: 215 },
  // Draws both record charts.
  history: { initialKiB: 360, completeKiB: 400 },
  search: { initialKiB: 255, completeKiB: 255 },
  review: { initialKiB: 250, completeKiB: 250 },
  // Draft fields bring the form controls with them.
  submissions: { initialKiB: 220, completeKiB: 220 },
};

// Each workflow includes all of its independently hydrated islands. Keep this
// inventory in sync with page composition; locale routes share the same code.
const budgets: EntryBudget[] = [
  {
    // Loads on every page, so it must stay tiny: the document head, the header search,
    // thumbnail previews, the notification bell's badge and the footer appearance switch.
    entries: [
      "src/layouts/DocumentHead.astro?astro&type=script&index=0&lang.ts",
      "src/layouts/DocumentHead.astro?astro&type=script&index=1&lang.ts",
      "src/layouts/DocumentHead.astro?astro&type=script&index=2&lang.ts",
      "src/layouts/DocumentHead.astro?astro&type=script&index=3&lang.ts",
      "src/layouts/DocumentHead.astro?astro&type=script&index=4&lang.ts",
      "src/layouts/DocumentHead.astro?astro&type=script&index=5&lang.ts",
      "src/layouts/CatalogueLayout.astro?astro&type=script&index=0&lang.ts",
      "src/layouts/CatalogueLayout.astro?astro&type=script&index=1&lang.ts",
      "src/layouts/CatalogueLayout.astro?astro&type=script&index=2&lang.ts",
      "src/layouts/NotificationBell.astro?astro&type=script&index=0&lang.ts",
    ],
    label: "Shared page scripts",
    // Most of this is the header search, the link hover cards, tooltips, and Vite's helper for
    // loading the rest on demand: the key listener, the visitor's place in a listing, and
    // updating the page in place.
    initialKiB: 10.5,
    completeKiB: 17,
    renderer: false,
  },
  {
    // The site's tooltips, on workbench pages too.
    entries: ["src/workbench/WorkbenchLayout.astro?astro&type=script&index=0&lang.ts"],
    label: "Workbench page script",
    initialKiB: 2,
    completeKiB: 2,
    renderer: false,
  },
  // Each workbench page hydrates its group's stories as one island.
  ...Object.keys(GROUPS).map((slug) => ({
    entries: [
      `src/workbench/stories/${slug.charAt(0).toUpperCase() + slug.slice(1)}Stories.svelte`,
    ],
    label: `Design workbench: ${slug}`,
    ...(workbenchBudgets[slug] ?? workbenchBudget),
  })),
  {
    entries: ["src/workbench/stories/DraftEditorPreview.svelte"],
    label: "Design workbench: draft editor preview",
    // The full editor includes its attachment and schematic preview controls.
    initialKiB: 312,
    completeKiB: 312,
  },
  {
    entries: ["src/workbench/stories/SubmissionReviewPreview.svelte"],
    label: "Design workbench: submission review preview",
    initialKiB: 270,
    completeKiB: 320,
  },
  {
    // Loads only when a visitor opens a schematic in 3D. Nucleation's WebAssembly (about 1 MB
    // gzip) comes on top and is not counted.
    entries: ["node_modules/@openschematic/renderer/src/index.ts"],
    label: "Schematic viewer, on demand",
    initialKiB: 195,
    completeKiB: 295,
    renderer: false,
  },
  {
    // Loads when a visitor focuses the header search or presses its shortcut. About 160 KiB: Svelte,
    // the dialog primitive, the shared message catalog, the API client and the query cache.
    entries: ["src/features/catalogue/search/quick-search.ts"],
    label: "Header search, on demand",
    initialKiB: 200,
    completeKiB: 200,
    renderer: false,
  },
  {
    // Loads when a visitor asks which keyboard shortcuts work.
    entries: ["src/features/catalogue/search/shortcut-help.ts"],
    label: "Keyboard shortcuts, on demand",
    initialKiB: 128,
    completeKiB: 128,
    renderer: false,
  },
  {
    // Loads when a visitor first submits a form, before it posts.
    entries: ["src/layouts/in-place.ts"],
    label: "Forms in place, on demand",
    initialKiB: 12,
    completeKiB: 12,
    renderer: false,
  },
  {
    // Loads when a visitor opens a short form, such as saving a filter, over the page.
    entries: ["src/layouts/form-dialog.ts"],
    label: "Form dialog, on demand",
    initialKiB: 128,
    completeKiB: 128,
    renderer: false,
  },
  {
    // Loads on the first hover over a link to a build, record, tag or creator: Svelte, the
    // catalogue cards, the message catalog and the API client.
    entries: ["src/features/catalogue/link-previews/link-preview-cards.ts"],
    label: "Link previews, on demand",
    initialKiB: 152,
    completeKiB: 152,
    renderer: false,
  },
  ...["Build", "Record"].map((kind) => ({
    entries: [`src/features/catalogue/${kind.toLowerCase()}s/${kind}Filters.svelte`],
    deferredEntries: [`src/features/catalogue/${kind.toLowerCase()}s/${kind}ScopePicker.svelte`],
    label: `${kind} filters`,
    ...interactiveBudget,
    initialKiB: kind === "Build" ? 155 : 178,
  })),
  {
    entries: [],
    deferredEntries: ["src/features/catalogue/records/RecordFrontierChart.svelte"],
    label: "Record frontier chart",
    ...interactiveBudget,
    completeKiB: 270,
  },
  {
    entries: ["src/features/catalogue/HumanCheck.svelte"],
    label: "Report form",
    ...interactiveBudget,
  },
  {
    entries: [
      "src/features/submissions/DraftEditor.svelte",
      "src/pages/drafts/[id]/index.astro?astro&type=script&index=0&lang.ts",
    ],
    // The build page's gallery, when Preview opens, with its lightbox and 3D viewer, and the
    // form for a door that can be built at other sizes.
    deferredEntries: [
      "src/features/catalogue/builds/BuildMedia.svelte",
      "src/features/submissions/ExpansionField.svelte",
      "src/features/submissions/MovementsField.svelte",
    ],
    label: "Draft editor",
    // Every form shows the info popovers, credit menus with creator suggestions, date field and
    // file previews, so none of them can wait.
    initialKiB: 300,
    completeKiB: 340,
  },
  {
    // Deleting a draft from My builds asks in a dialog that submits a form. The list hydrates
    // when idle; until then Delete links to the confirmation without JavaScript.
    entries: [],
    deferredEntries: ["src/features/submissions/DraftList.svelte"],
    label: "My builds: draft list",
    ...interactiveBudget,
  },
  {
    // A draft that failed to load: copying the help message and deleting the draft.
    entries: ["src/ui/patterns/ConfirmForm.svelte", "src/ui/patterns/CopyField.svelte"],
    label: "Draft that failed to open",
    ...interactiveBudget,
  },
  ...[
    "AccountSettings",
    "AppsAndDevices",
    "Connections",
    "NotificationSettings",
    "Preferences",
    "ProfileForm",
    "Servers",
    "SignIns",
  ].map((page) => ({
    entries: [
      `src/features/settings/${page}.svelte`,
      ...(page === "ProfileForm" ? ["src/features/settings/SettingSwitch.svelte"] : []),
    ],
    label: `Settings: ${page}`,
    ...interactiveBudget,
    initialKiB: 155,
  })),
  {
    // Acting on notifications in place. Most of it is the message catalog and the tooltip
    // primitive on the row actions.
    entries: ["src/features/notifications/NotificationList.svelte"],
    label: "Notification inbox",
    ...interactiveBudget,
    initialKiB: 155,
  },
  {
    // The bell's panel hydrates when a signed-in visitor first opens it, then reads the inbox
    // from the API.
    entries: [],
    deferredEntries: ["src/features/notifications/NotificationPanel.svelte"],
    label: "Notification panel, on open",
    ...interactiveBudget,
  },
  {
    // Shows what a form did.
    entries: ["src/ui/feedback/toast.ts"],
    label: "Toast, on demand",
    initialKiB: 2,
    completeKiB: 2,
    renderer: false,
  },
  {
    // Saying who made builds or what a creator's page should say: rows of accounts and links,
    // and a search for the other person.
    entries: [
      "src/features/catalogue/creators/CreatorSuggest.svelte",
      "src/features/catalogue/creators/CreditSuggest.svelte",
    ],
    label: "Creator suggestions",
    ...interactiveBudget,
    // The whole page is the form, with its selects and the person search.
    initialKiB: 185,
  },
  {
    // What others recorded about you, in profile settings. Removing one asks in a dialog.
    entries: [],
    deferredEntries: ["src/features/catalogue/creators/ManagedHandles.svelte"],
    label: "Recorded accounts",
    ...interactiveBudget,
  },
  {
    // Deleting a saved filter asks in a dialog.
    entries: [],
    deferredEntries: ["src/features/catalogue/filters/SavedFilterList.svelte"],
    label: "Saved filters",
    ...interactiveBudget,
  },
  {
    // The build page's gallery. PhotoSwipe loads when a visitor opens the lightbox.
    entries: ["src/features/catalogue/builds/BuildMedia.svelte"],
    label: "Build gallery",
    ...interactiveBudget,
    initialKiB: 124,
  },
  {
    // "Add to collection…" on build, record and creator pages, hydrated when the page is idle.
    // Most of it is the dialog, the query cache and the API client.
    entries: [],
    deferredEntries: ["src/features/catalogue/collections/CollectionPicker.svelte"],
    label: "Add to collection picker",
    ...interactiveBudget,
  },
  {
    // The favourite star on build pages, hydrated when the page is idle. It shares the API
    // client with the collection picker.
    entries: [],
    deferredEntries: ["src/features/catalogue/builds/FavouriteToggle.svelte"],
    label: "Favourite star",
    ...interactiveBudget,
  },
  {
    // An expandable door's sizes on its build page, measured as they are typed.
    entries: [],
    deferredEntries: ["src/features/catalogue/builds/DoorSizes.svelte"],
    label: "Door sizes",
    ...interactiveBudget,
  },
  {
    // The menus under a record's title that open it at another size, pattern or restriction.
    entries: [],
    deferredEntries: ["src/features/catalogue/records/RecordVariants.svelte"],
    label: "Record variants",
    ...interactiveBudget,
  },
  {
    // A smallest door record's other sizes, hydrated when they come into view.
    entries: [],
    deferredEntries: ["src/features/catalogue/records/RecordSizes.svelte"],
    label: "Record sizes",
    ...interactiveBudget,
  },
  {
    // The release field members report results with on build pages, hydrated when visible.
    entries: [],
    deferredEntries: ["src/features/catalogue/builds/VersionReport.svelte"],
    label: "Version report",
    ...interactiveBudget,
  },
  {
    // A collection's owner editing it; readers hydrate only the copy-link button. Only owners
    // in edit mode load it, at once, so it gets more room than reading pages. The dialog that
    // asks before deleting shares the editor's revision, so it can't be a separate island.
    entries: ["src/features/catalogue/collections/CollectionPage.svelte"],
    deferredEntries: ["src/ui/actions/CopyButton.svelte"],
    label: "Collection editor",
    initialKiB: 210,
    completeKiB: 215,
  },
  {
    entries: ["src/pages/admin/access/change.astro?astro&type=script&index=0&lang.ts"],
    label: "Suggesting people for an access change",
    renderer: false,
    initialKiB: 2,
    completeKiB: 2,
  },
  {
    entries: ["src/pages/review/index.astro?astro&type=script&index=0&lang.ts"],
    label: "Opening a tag to manage",
    renderer: false,
    initialKiB: 3,
    completeKiB: 5,
  },
  {
    // Staff only: the draft editor's fields, upload controls and decision forms on one page.
    entries: ["src/features/submissions/SubmissionEditor.svelte"],
    deferredEntries: [
      "src/features/submissions/ExpansionField.svelte",
      "src/features/submissions/MovementsField.svelte",
    ],
    label: "Submission review",
    initialKiB: 300,
    completeKiB: 340,
  },
  {
    // Picks the version to compare with. The comparison is rendered before this loads when idle.
    entries: [],
    deferredEntries: ["src/features/submissions/VersionChanges.svelte"],
    label: "Submission versions",
    ...interactiveBudget,
  },
  {
    // Fetches a submission's records after its page opens.
    entries: ["src/features/catalogue/records/PendingRecords.svelte"],
    label: "Submission records",
    ...interactiveBudget,
    initialKiB: 112,
  },
  {
    entries: ["src/features/catalogue/review/FileSorter.svelte"],
    label: "Sorting files in review",
    ...interactiveBudget,
    // Staff only: the build comparison brings the formatting and message catalog.
    initialKiB: 145,
  },
  {
    entries: ["src/features/catalogue/review/OneOffNames.svelte"],
    label: "Changing one-off tags in review",
    ...interactiveBudget,
    // Staff only: the build links bring the formatting and message catalog.
    initialKiB: 130,
  },
  {
    // Staff deciding tag names in place: mostly the combobox primitive and the message catalog.
    entries: ["src/features/catalogue/review/TagNameList.svelte"],
    label: "Tag review queue",
    ...interactiveBudget,
    initialKiB: 170,
  },
  {
    entries: ["src/workbench/DraftTrial.svelte"],
    label: "Svelte draft trial",
    ...interactiveBudget,
    initialKiB: 133,
  },
];
const clientDirectory = path.resolve("dist/client");
const manifest = JSON.parse(
  await readFile(path.join(clientDirectory, ".vite/manifest.json"), "utf8"),
) as BundleManifest;
const assets = (await readdir(path.join(clientDirectory, "_astro"), { recursive: true }))
  .filter((file) => file.endsWith(".js"))
  .toSorted();
if (assets.length === 0)
  throw new Error("No emitted client JavaScript; run the production build first.");
const sizes = new Map(
  await Promise.all(
    assets.map(async (file): Promise<[string, number]> => {
      const name = `_astro/${file.replaceAll(path.sep, "/")}`;
      return [
        name,
        gzipSync(await readFile(path.join(clientDirectory, name)), { level: 9 }).byteLength,
      ];
    }),
  ),
);
const results = evaluateBudgets(
  manifest,
  sizes,
  budgets,
  "node_modules/@astrojs/svelte/dist/client.js",
);
const failures: string[] = [];
for (const result of results) {
  console.info(
    `${result.label}: initial ${(result.initialBytes / 1024).toFixed(1)} / ${result.initialKiB} KiB; complete ${(result.completeBytes / 1024).toFixed(1)} / ${result.completeKiB} KiB gzip`,
  );
  if (result.initialBytes > result.initialKiB * 1024)
    failures.push(`${result.label}: initial download budget exceeded`);
  if (result.completeBytes > result.completeKiB * 1024)
    failures.push(`${result.label}: complete workflow budget exceeded`);
}
const total = sizes
  .values()
  .toArray()
  .reduce((sum, size) => sum + size, 0);
console.info(
  `All emitted JavaScript: ${(total / 1024).toFixed(1)} KiB gzip (informational; unrelated workflows are not combined).`,
);
if (failures.length > 0) throw new Error(failures.join("\n"));
