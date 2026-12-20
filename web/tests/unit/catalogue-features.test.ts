import { render, screen, within } from "@testing-library/svelte";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import TagNameList from "@/features/catalogue/review/TagNameList.svelte";
import CommunityTagReview from "@/features/catalogue/review/CommunityTagReview.svelte";
import BuildDetailPage from "@/features/catalogue/BuildDetail.svelte";
import BuildPreview from "@/features/catalogue/BuildPreview.svelte";
import BuildRow from "@/features/catalogue/BuildRow.svelte";
import BuildTable from "@/features/catalogue/BuildTable.svelte";
import BuildVersions from "@/features/catalogue/BuildVersions.svelte";
import RecordDetail from "@/features/catalogue/RecordDetail.svelte";
import RecordList from "@/features/catalogue/RecordList.svelte";
import RecordShowcase from "@/features/catalogue/RecordShowcase.svelte";
import { buildName, buildShareImage, recordDestination } from "@/features/catalogue/presentation";
import { similarTags } from "@/ui/lib/similar-tags";
import type { PublicRecordSummary } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import {
  buildDetailScenarios,
  buildFixtures,
  buildVersionScenarios,
  recordDetail,
  recordDetailScenarios,
  recordFixtures,
  irisName,
} from "@/workbench/fixtures";

const java = (minor: number, patch: number) =>
  ({ edition: "Java", major: 1, minor, patch }) as const;
const run = (first: number, last: number) => ({ first: java(21, first), last: java(21, last) });

describe("catalogue", () => {
  it("keeps the entire original visible when a build has no medium preview", () => {
    const [build] = buildFixtures();
    if (!build) throw new Error("The workbench needs a build fixture.");
    render(BuildPreview, { build });
    expect(screen.getByRole("img")).toHaveClass("object-contain");
  });

  it.each([
    [
      "Fastest Smallest 5×5 Piston Door (Directional)",
      "Java",
      "/records/java/7-fastest-smallest-5-5-piston-door-directional",
    ],
    ["Plus Sign Façade", "Java", "/records/java/7-plus-sign-facade"],
    ["最小的门", "Bedrock", "/records/bedrock/7"],
  ] as const)("addresses the record named %s under its edition", (inline, edition, path) => {
    const catalogue_name = { formal: { first_line: inline, second_line: null }, inline };
    expect(recordDestination({ record_id: 7, catalogue_name, edition }).path).toBe(path);
  });

  it("announces the review prefix and AI marker on the build link", () => {
    const [fixture] = buildFixtures();
    if (!fixture) throw new Error("The workbench needs a build fixture.");
    const build = { ...fixture, status: "pending", details_need_verification: true } as const;
    render(BuildRow, { build });
    const verified = { ...build, details_need_verification: false };
    expect(buildName(build)).toBe(buildName(verified));
    expect(buildShareImage(build)).toEqual(buildShareImage(verified));
    const link = screen.getByRole("link", {
      name: /Pending: .*A language model imported these build details. Verification is pending./,
    });
    expect(
      within(link).getByRole("img", {
        name: "A language model imported these build details. Verification is pending.",
      }),
    ).toHaveTextContent("🤖");
  });

  it("keeps each timing column in one unit and shows the other unit on hover", () => {
    const [fixture] = buildFixtures();
    if (!fixture) throw new Error("The workbench needs a build fixture.");
    render(BuildTable, {
      caption: "Builds",
      builds: [
        { ...fixture, id: 1, opening_time: 14, closing_time: 14 },
        { ...fixture, id: 2, opening_time: 70, closing_time: 20 },
      ],
    });
    // One opening is over three seconds, so the whole opening column switches to seconds.
    const [quick] = screen.getAllByText("0.7 s");
    expect(quick).toHaveAttribute("title", "14 game ticks");
    expect(quick).toHaveAttribute("datetime", "PT0.7S");
    expect(screen.getAllByText("3.5 s")).not.toHaveLength(0);
    const [closing] = screen.getAllByText("14 gt");
    expect(closing).toHaveAttribute("title", "0.7 seconds");
  });

  it("explains an empty record list and links to the next page", () => {
    render(RecordList, { records: [], prevHref: null, nextHref: "/records?cursor=abc" });
    expect(screen.getByText(m.recordsEmpty())).toBeVisible();
    const pages = screen.getByRole("navigation", { name: m.navPagination() });
    expect(within(pages).getByRole("link", { name: m.commonNext() })).toHaveAttribute(
      "href",
      "/records?cursor=abc",
    );
  });

  it("lists records as linked cards under the page title", () => {
    const records = recordFixtures();
    render(RecordList, { records, prevHref: null, nextHref: null });
    const heading = screen.getByRole("heading", { level: 2, name: m.storySmallestIris() });
    expect(within(heading).getByRole("link")).toHaveAttribute(
      "href",
      "/records/java/902-smallest-iris-door?version=7",
    );
    expect(screen.getByText(m.recordRefreshPending(), { exact: false })).toBeVisible();
  });

  it("loads at most one small image per record and skips originals while backfill is pending", () => {
    const [shared, pending] = recordFixtures();
    const [holder] = shared?.holders ?? [];
    if (!shared || !pending || !holder)
      throw new Error("The workbench needs a record with a holder.");
    const preview = {
      kind: "image" as const,
      url: "https://example.com/original.png",
      thumbnail_url: "https://example.com/thumbnail.webp",
    };
    const { container } = render(RecordList, {
      records: [
        {
          ...shared,
          holders: [
            { ...holder, preview },
            { ...holder, build_id: holder.build_id + 1, preview },
          ],
        },
        { ...pending, holders: [{ ...holder, preview: { ...preview, thumbnail_url: null } }] },
      ],
      prevHref: null,
      nextHref: null,
    });

    const images = container.querySelectorAll("img");
    expect(images).toHaveLength(1);
    expect(images[0]).toHaveAttribute("src", preview.thumbnail_url);
    expect(images[0]).toHaveAttribute("loading", "lazy");
  });

  it("shows one holder apart from contenders and tied builds, or says there is none", () => {
    const [fastest, smallest] = recordFixtures();
    const [, tied, contender] = buildFixtures();
    if (!fastest || !smallest || !tied || !contender)
      throw new Error("The workbench needs two record and three build fixtures.");
    const holder = { ...buildDetailScenarios().door, given_name: "Vault" };
    const { unmount } = render(RecordDetail, {
      record: recordDetail(fastest, [holder], {
        holder,
        tied_builds: [tied],
        contender_builds: [contender],
        gaps: [{ build_id: contender.id, field: "opening_visible" }],
      }),
    });
    expect(
      screen.getByRole("heading", { level: 1, name: fastest.catalogue_name.formal.first_line }),
    ).toBeVisible();
    // jsdom joins the block subtitle without a space; browsers separate it.
    const featured = screen.getByRole("heading", {
      level: 2,
      name: `Vault${holder.catalogue_name.inline}`,
    });
    expect(within(featured).getByRole("link")).toHaveAttribute("href", `/builds/${holder.id}`);
    // The holder's specifications show here, not only on its own page.
    expect(screen.getByRole("region", { name: m.buildSpecifications() })).toBeVisible();
    const contenders = screen.getByRole("region", { name: m.recordContenders() });
    expect(
      within(contenders).getByText(m.buildMissingFacts({ facts: "Visible opening time" })),
    ).toBeVisible();
    const ties = screen.getByRole("region", { name: m.recordTied() });
    expect(within(ties).getByRole("link", { name: tied.catalogue_name.inline })).toBeVisible();
    expect(within(ties).queryByRole("link", { name: "Vault" })).toBeNull();
    unmount();

    render(RecordDetail, { record: recordDetail(smallest, []) });
    expect(screen.getByText(m.recordNoHolders())).toBeVisible();
  });

  it("keeps the release when switching criterion and offers each ranked release", () => {
    const [fastest] = recordFixtures();
    if (!fastest) throw new Error("The workbench needs a record fixture.");
    const release = (patch: number) => ({ version_id: patch, major: 1, minor: 21, patch });
    const name = fastest.catalogue_name;
    render(RecordDetail, {
      record: recordDetail(fastest, [], {
        criterion: "fastest",
        release: release(7),
        criteria: [
          { record_id: fastest.record_id, catalogue_name: name, criterion: "fastest" },
          { record_id: 8, catalogue_name: name, criterion: "smallest" },
        ],
        releases: [
          { releases: [release(7), release(6)], span: run(6, 7), holder_build_ids: [] },
          { releases: [release(4)], span: run(4, 4), holder_build_ids: [] },
        ],
      }),
    });
    const criteria = screen.getByRole("navigation", { name: m.recordCriteria() });
    expect(within(criteria).getByRole("link", { name: "Smallest" })).toHaveAttribute(
      "href",
      expect.stringMatching(/^\/records\/java\/8(-[^?]*)?\?version=7$/),
    );
    // The menu's popover is closed, which hides its list from role queries.
    const versions = screen.getByLabelText(m.recordVersionScope(), { selector: "ul" });
    expect(
      within(versions)
        .getAllByRole("link", { hidden: true })
        .map((link) => link.textContent.trim()),
    ).toEqual(["All time", "1.21.7", "1.21.6", "1.21.4"]);
  });

  it("names the edition and the scope, and says when a release has no holder", () => {
    const [record] = recordFixtures();
    if (!record) throw new Error("The workbench needs a record fixture.");
    const release = { version_id: 7, major: 1, minor: 21, patch: 7 };
    render(RecordDetail, { record: recordDetail(record, [], { edition: "Bedrock", release }) });
    expect(
      screen.getByRole("link", {
        name: m.recordsInEdition({ edition: m.recordsEditionBedrock() }),
      }),
    ).toBeVisible();
    expect(screen.getByText("1.21.7")).toBeVisible();
    expect(screen.getByText(m.recordNoHoldersIn({ release: "1.21.7" }))).toBeVisible();
  });

  it("identifies a retired record without holder history", () => {
    const { retired } = recordDetailScenarios();
    render(RecordDetail, { record: { ...retired, history: [] } });
    expect(screen.getByText(m.recordRetired())).toBeVisible();
  });

  it("lists each run of releases with every holder on its own line", () => {
    const [record] = recordFixtures();
    const [first, second] = buildFixtures();
    if (!record || !first || !second)
      throw new Error("The workbench needs record and build fixtures.");
    const mention = (build: typeof first) => ({ ...build, build_id: build.id });
    const release = (patch: number) => ({ version_id: patch, major: 1, minor: 21, patch });
    render(RecordDetail, {
      record: recordDetail(record, [first], {
        releases: [
          {
            releases: [release(8), release(5)],
            span: run(5, 8),
            holder_build_ids: [1],
            holders: [mention(first)],
          },
          {
            releases: [release(4)],
            span: run(4, 4),
            holder_build_ids: [1, 2],
            holders: [mention(first), mention(second)],
          },
        ],
      }),
    });
    const table = screen.getByRole("table", { name: m.recordByRelease() });
    const span = within(table).getByRole("row", {
      name: new RegExp(m.buildReleaseRange({ first: "1.21.5", last: "1.21.8" })),
    });
    expect(within(span).getAllByRole("link")).toHaveLength(1);
    const shared = within(table).getByRole("row", { name: /^1\.21\.4/ });
    expect(
      within(shared)
        .getAllByRole("link")
        .map((link) => link.getAttribute("href")),
    ).toEqual(["/builds/1", "/builds/2"]);
  });

  it("shows each frontier performance and links the build that earned it", () => {
    const [record] = recordFixtures();
    if (!record) throw new Error("The workbench needs a record fixture.");
    render(RecordDetail, {
      record: recordDetail(record, [], {
        criterion: "frontier",
        frontier: {
          points: [
            { volume: 80, timings: [12], holder_ids: [1], tied_ids: [] },
            { volume: 90, timings: [9], holder_ids: [2], tied_ids: [3] },
          ],
        },
      }),
    });
    const table = screen.getByRole("table", { name: "Speed-Size Frontier" });
    const row = within(table).getByRole("row", { name: /90/ });
    expect(within(row).getByRole("rowheader")).toHaveTextContent("90");
    expect(
      within(row)
        .getAllByRole("link")
        .map((link) => link.getAttribute("href")),
    ).toEqual(["/builds/2", "/builds/3"]);
    expect(screen.queryByText(m.recordCoHolders())).toBeNull();
  });

  it("charts the frontier, naming steps that only improve a later timing", () => {
    render(RecordDetail, { record: recordDetailScenarios().frontier });
    const chart = screen.getByRole("figure", { name: /Opening time/ });
    // 150 blocks ties 120 blocks on opening and wins on closing, 30 to 26 ticks.
    expect(
      within(chart).getByRole("link", { name: /^150 blocks, Closing time 4 .* faster/ }),
    ).toHaveAttribute("href", "/builds/103");
    // The smallest point has no opening time and the fastest no volume.
    expect(within(chart).getAllByText(m.buildTimingUnknown())).toHaveLength(2);
    // No point has a reset time, so the table leaves those columns out.
    const table = screen.getByRole("table");
    expect(within(table).queryByRole("columnheader", { name: /reset/i })).toBeNull();
  });

  it("explains a shared record using the highest-priority missing holder fact", () => {
    const [record] = recordFixtures();
    const builds = buildFixtures().slice(0, 2);
    if (!record) throw new Error("The workbench needs a record fixture.");
    render(RecordDetail, {
      record: recordDetail(record, builds, {
        gaps: [
          { build_id: 99999, field: "opening" },
          ...builds.map((build) => ({ build_id: build.id, field: "opening_visible" as const })),
          ...builds.map((build) => ({ build_id: build.id, field: "completion_at" as const })),
        ],
      }),
    });
    const holders = screen.getByRole("region", { name: m.recordCoHolders() });
    expect(
      within(holders).getByText(m.recordCoHoldersMissing({ field: "Visible opening time" })),
    ).toBeVisible();
    expect(
      within(holders).getAllByText(
        m.buildMissingFacts({ facts: "Visible opening time and Completion date" }),
      ),
    ).toHaveLength(2);
    expect(screen.queryByRole("region", { name: m.recordContenders() })).toBeNull();
  });
});

it("sets names that match no official tag apart from the tags", () => {
  const { door } = buildDetailScenarios();
  render(BuildDetailPage, { build: { ...door, unofficial_tags: ["Glassless"] } });

  const unofficial = screen.getByRole("list", { name: m.buildUnofficialTags() });
  expect(within(unofficial).getByText("Glassless")).toBeVisible();
  expect(
    within(screen.getByRole("list", { name: m.buildTags() })).queryByText("Glassless"),
  ).toBeNull();
});

it("shows the catalogue volume when a build has no enclosing dimensions", () => {
  const { door } = buildDetailScenarios();
  render(BuildDetailPage, {
    build: {
      ...door,
      dimensions: { width: null, height: null, depth: null },
      reported_volume: 96,
      reported_volume_approximate: true,
      volume: 96,
      volume_approximate: true,
      opening_time: 8,
      opening_time_approximate: true,
    },
  });

  expect(screen.getByText(m.catalogueVolume())).toBeVisible();
  expect(screen.queryByText(m.buildReportedVolume())).toBeNull();
  expect(screen.getByText(m.buildApproximateMeasurement({ value: "96 blocks" }))).toBeVisible();
  expect(screen.getByText(m.buildApproximateMeasurement({ value: "8 gt" }))).toBeVisible();
  expect(screen.queryByText(m.buildDimensions())).toBeNull();
});

it("explains the discrepancy between exact volumes on the build detail", () => {
  const { door } = buildDetailScenarios();
  render(BuildDetailPage, {
    build: {
      ...door,
      dimensions: { width: 4, height: 5, depth: 6 },
      reported_volume: 96,
      volume: 120,
      volume_conflict: true,
    },
  });

  expect(
    screen.getByText("Dimensions imply 120 blocks. Submitted volume is 96 blocks."),
  ).toBeVisible();
  expect(screen.getByText("120 blocks", { exact: true })).toBeVisible();
  expect(screen.queryByText("96 blocks", { exact: true })).toBeNull();
});

it("shows each family's physical dimensions independently of the sample and door opening", () => {
  const { door } = buildDetailScenarios();
  if (door.details.category !== "Door") throw new Error("Expected door fixture");
  render(BuildDetailPage, {
    build: {
      ...door,
      dimensions: { width: 9, height: 5, depth: 10 },
      details: {
        ...door.details,
        door_dimensions: { width: 8, height: 3, depth: 1 },
        parameterization: {
          branches: [
            { domain: "6≤n≤13", build_dimensions: { width: "(n+1)", height: 5, depth: 10 } },
            { label: "Alternate", build_dimensions: { width: "n" }, volume: "24+24n" },
          ],
        },
      },
    },
  });
  for (const fact of [
    "(n+1) × 5 × 10",
    "n × ? × ?",
    "8 × 3 × 1",
    "9 × 5 × 10",
    "6≤n≤13",
    "24+24n",
  ]) {
    expect(screen.getByText(fact)).toBeVisible();
  }
  expect(screen.getByText(m.buildSampleVolume())).toBeVisible();
});

it("brackets compound opening formulas and drops a depth of one", () => {
  const { door } = buildDetailScenarios();
  if (door.details.category !== "Door") throw new Error("Expected door fixture");
  render(BuildDetailPage, {
    build: {
      ...door,
      dimensions: { width: null, height: null, depth: null },
      details: {
        ...door.details,
        parameterization: {
          parameters: [{ name: "n", meaning: "Number of segments" }],
          branches: [
            { opening_width: "2n+1", opening_height: "3", opening_depth: "1" },
            { opening_width: "n", opening_depth: "2" },
          ],
        },
      },
    },
  });

  expect(screen.getByText("(2n+1) × 3")).toBeVisible();
  expect(screen.getByText("n × ? × 2")).toBeVisible();
  expect(screen.getByText("n = Number of segments")).toBeVisible();
  expect(screen.queryByText(m.buildSampleDimensions())).toBeNull();
  expect(screen.queryByText(m.buildSampleVolume())).toBeNull();
});

it("shows extender timings and length without offering an unavailable edit", () => {
  const { extender, door } = buildDetailScenarios();
  if (extender.details.category !== "Extender" || !door.viewer)
    throw new Error("Expected extender and viewer fixtures");
  render(BuildDetailPage, {
    build: {
      ...extender,
      version_spec: null,
      version_ranges: [{ first: java(21, 0), last: java(21, 4) }],
      details: { ...extender.details, extender_type: "Double piston", retraction_time: 8 },
      viewer: { ...door.viewer, edit_mode: "unavailable" },
    },
  });

  expect(screen.getByText(m.buildExtension())).toBeVisible();
  expect(screen.getByText(m.buildRetraction())).toBeVisible();
  expect(screen.getByText(m.buildExtensionLength())).toBeVisible();
  expect(screen.getByText("Double piston")).toBeVisible();
  expect(screen.getByText("Java 1.21.0 – 1.21.4")).toBeVisible();
  expect(screen.queryByRole("button", { name: m.submissionEdit() })).toBeNull();
  expect(screen.queryByRole("button", { name: m.submissionEditBuild() })).toBeNull();
});

it("distinguishes an open declaration from a tested release in a second edition", () => {
  const { door } = buildDetailScenarios();
  render(BuildDetailPage, {
    build: {
      ...door,
      compatibility: {
        editions: [
          {
            edition: "Java",
            claims: [
              { kind: "between", first: "1.16.0", last: "1.20.4" },
              { kind: "from", first: "1.21.2" },
            ],
          },
          { edition: "Bedrock", claims: [] },
        ],
      },
      version_ranges: [
        { first: java(16, 0), last: java(20, 4) },
        { first: java(21, 2), last: java(21, 5), through_newest: true },
        {
          first: { ...java(20, 0), edition: "Bedrock" },
          last: { ...java(20, 0), edition: "Bedrock" },
        },
      ],
    },
  });
  expect(screen.getByText("Java 1.16.0 – 1.20.4 and 1.21.2+")).toBeVisible();
  expect(screen.getByText("Bedrock 1.20.0")).toBeVisible();
});

it("says when a build is untested since submission, and otherwise lists each tested result", () => {
  const { untested, tested } = buildVersionScenarios();
  const { unmount } = render(BuildVersions, { build: untested.build });
  expect(
    screen.getByText(m.buildVersionsBuiltInUntested({ release: "Java 1.20.4" })),
  ).toBeVisible();
  expect(screen.queryByRole("list")).toBeNull();
  unmount();

  render(BuildVersions, { build: tested.build });
  for (const [version, ...notes] of [
    ["Java 1.20.4", m.buildVersionsStatusWorks(), m.buildCompatibilitySubmissionDate()],
    // Assumed releases get no badge, and no date borrowed from the release they rest on.
    ["Java 1.20.5 – 1.21.3", m.buildCompatibilityAssumed()],
    [
      "Java 1.21.4",
      m.buildVersionsStatusWorks(),
      m.buildCompatibilityTestedBy({ name: "SoulBanished" }),
    ],
    [
      "Java 1.21.5 – 26.3.0",
      m.buildVersionsStatusFails(),
      m.buildCompatibilityTestedBy({ name: "lum3nd0" }),
    ],
  ] as const) {
    const row = screen.getByText(version).closest("li");
    for (const note of notes) expect(row).toHaveTextContent(note);
  }
  expect(screen.getByText("Java 1.20.5 – 1.21.3").closest("li")).not.toHaveTextContent(
    m.buildVersionsStatusWorks(),
  );
});

describe("build detail links", () => {
  it("keeps secure downloads and videos the gallery cannot play, naming files by host", () => {
    const { door } = buildDetailScenarios();
    render(BuildDetailPage, {
      build: {
        ...door,
        original_message_url: "https://discord.example/message",
        links: {
          world_downloads: [
            "invalid",
            "http://downloads.example/insecure.zip",
            "https://downloads.example/",
          ],
          schematics: [],
        },
        media: [
          { kind: "video", url: "https://videos.example/movie" },
          { kind: "video", url: "https://media.example/raw.mkv", content_type: "video/x-matroska" },
          { kind: "video", url: "https://media.example/clip.mp4", content_type: "video/mp4" },
          {
            kind: "video",
            url: "https://youtu.be/8j1c4iGM3yI",
            embed_url: "https://www.youtube-nocookie.com/embed/8j1c4iGM3yI",
          },
        ],
        restrictions: { component_restrictions: ["No slime"] },
      },
    });
    expect(screen.getByRole("link", { name: "downloads.example" })).toHaveAttribute(
      "href",
      "https://downloads.example/",
    );
    expect(
      within(screen.getByRole("region", { name: m.buildDownloads() }))
        .getAllByRole("link", { name: m.buildVideo() })
        .map((link) => link.getAttribute("href")),
    ).toEqual(["https://videos.example/movie", "https://media.example/raw.mkv"]);
    expect(screen.queryByText("insecure.zip")).toBeNull();
    // The button names the external site after its label; jsdom drops the space between them.
    const original = new RegExp(`^${m.buildOriginalMessage()} ?\\(${m.catalogueExternal()}\\)$`);
    expect(screen.getByRole("link", { name: original })).toHaveAttribute(
      "href",
      "https://discord.example/message",
    );
    expect(screen.getByText("No slime")).toBeInTheDocument();
  });
});

it("links a record without a holder to its release's contenders", () => {
  const [, smallest] = recordFixtures();
  if (!smallest) throw new Error("The workbench needs two record fixtures.");
  render(RecordDetail, {
    record: recordDetail(smallest, [], {
      contenders: {
        category: "Door",
        edition: "Java",
        opening: "3x3x1",
        pattern_slug: ["regular"],
        pattern_match: "exact",
        version_id: 12,
      },
    }),
  });

  const link = screen.getByRole("link", { name: m.catalogueCategoryBuilds() });
  expect(new URL(link.getAttribute("href") ?? "", "https://catalogue.test").search).toBe(
    "?kind=door&opening=3x3x1&pattern=regular&pattern_match=exact&edition=Java&version=12",
  );
});

describe("build category links", () => {
  const category = (edition: "Java" | "Bedrock") => ({
    category: "Door" as const,
    edition,
    opening: "3x3x1",
    door_orientation: "Door" as const,
    pattern_slug: ["regular"],
    pattern_match: "exact" as const,
    restriction_slug: ["no-slime"],
  });
  const crumb = () =>
    within(screen.getByRole("navigation", { name: m.catalogueCategoryLinks() })).getAllByRole(
      "link",
    )[1];

  // Contenders have at least the category's restrictions; its records have exactly them.
  it("leads up to the category's builds and from records held to its records grid", () => {
    const { door } = buildDetailScenarios();
    render(BuildDetailPage, { build: { ...door, record_categories: [category("Java")] } });

    expect(crumb()).toHaveTextContent("3x3x1 Door");
    const records = within(screen.getByRole("region", { name: m.buildRecords() })).getByRole(
      "link",
      { name: m.buildCategoryRecords() },
    );
    const [builds, grid] = [crumb(), records].map(
      (link) => new URL(link?.getAttribute("href") ?? "", "https://catalogue.test"),
    );
    const filters = {
      kind: "door",
      opening: "3x3x1",
      door_type: "Door",
      pattern: "regular",
      pattern_match: "exact",
      restriction: "no-slime",
    };
    expect(builds?.pathname).toBe("/builds");
    expect(Object.fromEntries(builds?.searchParams ?? [])).toEqual({ ...filters, edition: "Java" });
    expect(grid?.pathname).toBe("/records/java");
    expect(Object.fromEntries(grid?.searchParams ?? [])).toEqual({
      ...filters,
      restriction_match: "exact",
      view: "grid",
    });
  });

  it("names editions only when the build has several", () => {
    const { door } = buildDetailScenarios();
    render(BuildDetailPage, {
      build: { ...door, record_categories: [category("Java"), category("Bedrock")] },
    });

    expect(crumb()).toHaveTextContent(
      m.catalogueCategoryNameInEdition({ name: "3x3x1 Door", edition: m.recordsEditionJava() }),
    );
  });
});

describe("build records", () => {
  it("names each record in full, a family's under when they were held", () => {
    const { door } = buildDetailScenarios();
    render(BuildDetailPage, { build: door });
    const records = screen.getByRole("region", { name: m.buildRecords() });
    expect(
      within(records).getByRole("link", { name: m.storyFastestFlushDoor() }),
    ).toBeInTheDocument();
    expect(within(records).getByText(m.recordFamilyNow())).toBeInTheDocument();
    expect(
      within(records).getByRole("link", {
        name: irisName([m.storyNoSlime(), m.storyNoObservers()]),
      }),
    ).toBeInTheDocument();
    // A record held only in older releases links to the newest of them.
    expect(
      within(records)
        .getByRole("link", { name: irisName([m.storyNoSlime()]) })
        .getAttribute("href"),
    ).toMatch(/\?version=4$/);
    expect(within(records).getByText(m.recordFormer())).toBeInTheDocument();
  });
});

describe("record showcase", () => {
  const name = (inline: string) => ({ formal: { first_line: inline, second_line: null }, inline });
  const holder = (build_id: number, title: string) => ({
    build_id,
    catalogue_name: name(title),
    given_name: null,
    creators: [],
    preview: null,
  });
  const smallest = (size: number, holders: ReturnType<typeof holder>[]): PublicRecordSummary => ({
    record_id: size,
    catalogue_name: name(`Smallest door ${String(size)}`),
    criterion: "smallest",
    build_kind: "door",
    category_id: size,
    category_name: name(`${String(size)}×${String(size)} door`),
    series_id: 1,
    series_name: name("Door"),
    edition: "Java",
    release: null,
    status: "resolved",
    metrics: { volume: { value: 120, unit: "blocks", display: "120 blocks" } },
    holder_build_ids: holders.map((build) => build.build_id),
    holders,
    door_opening: { width: size, height: size, depth: 1 },
  });

  it("shows the record at each opening, with every holder", () => {
    render(RecordShowcase, {
      rows: [
        {
          title: "Seamless doors",
          records: [
            smallest(3, [holder(1, "Copper Bolt"), holder(2, "Iris")]),
            { ...smallest(4, [holder(1, "Copper Bolt")]), door_opening: null },
          ],
        },
        { title: "Trapdoors", records: [] },
      ],
    });
    const row = screen.getByRole("list", { name: "Seamless doors" });
    expect(within(row).getByRole("link", { name: "3×3" })).toHaveAttribute(
      "href",
      "/records/java/3-smallest-door-3",
    );
    expect(within(row).getByText("Copper Bolt")).toBeVisible();
    expect(within(row).getByText("Iris")).toBeVisible();
    expect(within(row).queryByRole("link", { name: "Smallest door 4" })).toBeNull();
    expect(screen.queryByRole("heading", { name: "Trapdoors" })).toBeNull();
  });
});

it("lists creators who named their part beside the other roles", () => {
  const { door } = buildDetailScenarios();
  const [creator, layout] = door.credits ?? [];
  if (!creator || !layout) throw new Error("The door fixture credits a creator and a layout.");
  render(BuildDetailPage, {
    build: { ...door, credits: [{ ...creator, display_role: "Piston logic" }, layout] },
  });

  expect(
    screen.getByText(m.buildCreditPart({ name: creator.name, part: "Piston logic" })),
  ).toBeVisible();
  expect(screen.getByText(layout.name, { selector: "dd" })).toBeVisible();
});

it("says when a build was finished as precisely as it is known, and how", () => {
  const { door } = buildDetailScenarios();
  render(BuildDetailPage, {
    build: { ...door, completed: "2019-03", completion_evidence: "First shown in a video" },
  });

  expect(
    screen.getByText(
      m.buildCompletedEvidence({ date: "March 2019", evidence: "First shown in a video" }),
    ),
  ).toBeVisible();
});

it("offers a build kind change only to viewers who may make one", () => {
  const { door } = buildDetailScenarios();
  const viewer = {
    edit_mode: "direct" as const,
    can_edit: true,
    can_change_category: true,
    can_review: false,
    can_download_private_schematics: false,
    followed_account_subscription_ids: {},
    ballot: null,
  };
  const { unmount } = render(BuildDetailPage, {
    build: { ...door, status: "approved", viewer },
  });
  expect(screen.getByRole("link", { name: m.buildCategoryChange(), hidden: true })).toHaveAttribute(
    "href",
    `/builds/${door.id}/category`,
  );
  unmount();

  render(BuildDetailPage, {
    build: { ...door, status: "approved", viewer: { ...viewer, can_change_category: false } },
  });
  expect(screen.queryByRole("link", { name: m.buildCategoryChange(), hidden: true })).toBeNull();
});

describe("similar tags", () => {
  const tags = [
    { key: "full_seamless", name: "Full Seamless", aliases: [] },
    { key: "seamless", name: "Seamless", aliases: [] },
    { key: "zero_tick", name: "Zero tick", aliases: ["0-tick"] },
    { key: "flat", name: "Flat", aliases: [] },
  ];
  const keys = (name: string) => similarTags(name, tags).map((tag) => tag.key);

  it("ignores punctuation, forgives typos and checks aliases, best first", () => {
    expect(keys("Fully-seamless")).toEqual(["full_seamless", "seamless"]);
    expect(keys("0 tick")).toEqual(["zero_tick"]);
    expect(keys("Seamles")).toEqual(["seamless", "full_seamless"]);
    expect(keys("Piston door")).toEqual([]);
  });
});

it("keeps a split resumable and separates removing a label from deferring a build", async () => {
  const source = {
    id: 8,
    revision: 3,
    status: "archived" as const,
    name: "Survival",
    value_type: "none" as const,
    edition: null,
    query_name: null,
    proposer: null,
    created_at: "2026-01-01",
    previous_meanings: [
      { name: "Survival", description: "Cheap to build", revision: 1, until: "2026-02-01" },
    ],
  };
  const { rerender } = render(CommunityTagReview, {
    canRevise: true,
    canReassign: true,
    management: {
      current: source,
      tags: [source, { ...source, name: "Cheap", id: 9, status: "approved" }],
      uses: [{ build_id: 12, definition_revision: 1, inherited_from: 4, added_at: "2026-01-02" }],
      total: 1,
      previous: null,
      next: null,
    },
  });
  expect(screen.getByText(/Cheap to build/u)).toBeVisible();
  expect(screen.queryByRole("button", { name: m.reviewMergeTags() })).toBeNull();
  const select = screen.getByRole<HTMLSelectElement>("listbox");
  expect(select.selectedOptions).toHaveLength(0);
  expect(within(select).getByRole("option", { name: "Cheap" })).toHaveValue("9");
  expect(screen.getByRole("checkbox", { name: m.reviewRemoveTag() })).not.toBeChecked();
  const active = { ...source, status: "approved" as const, description: "Built without commands" };
  await rerender({
    management: {
      tags: [active, { ...active, id: 9, name: "Cheap" }],
      current: active,
      total: 0,
      uses: [],
      previous: null,
      next: null,
    },
  });
  expect(screen.getByRole("textbox", { name: m.draftTagDefinition() })).toHaveValue(
    active.description,
  );
  expect(screen.getByRole("button", { name: m.reviewMergeTags() })).toBeVisible();
  await rerender({ management: null });
  expect(screen.getByRole("link", { name: m.reviewManageTags() })).toHaveAttribute(
    "href",
    expect.stringContaining("manage=0"),
  );
});

it("reviews a measurement separately from a legacy label with the same name", async () => {
  const name = "Pistons";
  const item = { kind: "showcase" as const, name, builds: 0, examples: [], proposal: null };
  const proposal = {
    id: 42,
    revision: 3,
    name,
    status: "pending" as const,
    value_type: "numeric" as const,
    created_at: "2026-01-01",
    proposer: null,
    edition: null,
    query_name: null,
  };
  const fetch = vi
    .fn<typeof globalThis.fetch>()
    .mockResolvedValueOnce(Response.json({ message: "Definition changed" }, { status: 409 }))
    .mockResolvedValue(new Response(null, { status: 204 }));
  vi.stubGlobal("fetch", fetch);
  const user = userEvent.setup();
  render(TagNameList, {
    label: "Pending names",
    canApprove: true,
    canReject: true,
    names: [
      { ...item, proposal },
      { ...item, builds: 1, examples: buildFixtures().slice(0, 1) },
    ],
    choices: {
      pattern: [],
      restriction: [],
      showcase: [{ name: "Piston", key: "piston", aliases: ["P"] }],
    },
  });
  expect(screen.getByText("Numeric measurement")).toBeVisible();
  expect(
    screen.getByRole("button", { name: m.reviewTagMapNamed({ tag: "Piston" }) }),
  ).toBeVisible();
  const reject = screen.getByRole("button", { name: m.reviewTagReject() });
  await user.click(reject);
  expect(await screen.findByRole("alert")).toHaveTextContent("Definition changed");
  await user.click(reject);
  expect(await screen.findByText(m.reviewTagDropped())).toBeVisible();
  const body = fetch.mock.calls[1]?.[1]?.body;
  if (!(body instanceof FormData)) throw new TypeError("Missing decision");
  expect(Object.fromEntries(body)).toMatchObject({
    action: "measurement-reject",
    tag_id: "42",
    revision: "3",
  });
  await user.click(screen.getByRole("button", { name: m.reviewTagApprove() }));
  expect(await screen.findByText(m.reviewTagApproved())).toBeVisible();
});
