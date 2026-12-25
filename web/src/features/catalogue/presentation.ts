import { creditedNameRoute, creatorRoute } from "@/navigation/accounts";
import { buildRoute } from "@/navigation/builds";
import { officialTagRoute, tagRoute } from "@/navigation/tags";
import type {
  BuildCategory,
  BuildKind,
  BuildMedia,
  CatalogueName,
  CreatorStats,
  ExpansionBranch,
  ExpansionBuildDimensions,
  MetadataSearchEntry,
  MinecraftVersion,
  PublicBuildCreator,
  PublicBuildDimensions,
  PublicBuildPreview,
  PublicBuildStatus,
  PublicBuildSummary,
  PublicRecordSummary,
  RecordCriterion,
  RecordFact,
  RecordMetric,
  TagLink,
  ReleaseRange,
  CollectionVisibility,
} from "@/generated/types.gen";
import { withOpening } from "@/locales/openings";
import { formatList, formatListParts } from "@/locales/format";
import { durationText, TICKS_PER_SECOND, timeUnit, type TimeUnit } from "@/locales/durations";
import type { TimeText } from "@/ui/content/types";
import { hoverCard } from "@/ui/overlays/hover-card";
import { editionSummary, compatibilityEdition } from "@/locales/releases";
import * as m from "@/locales/messages.gen";
import { buildKindLabel, buildStatusLabel, recordFactLabel } from "@/locales/vocabulary.gen";
import { doorOpeningName } from "./door-opening";
import {
  recordDetailRoute,
  recordReportRoute,
  type Edition,
  type RecordScope,
} from "./records-route";

/**
 * What every build presentation needs. A build summary, a build detail, and a record holder
 * (through `holderBuild`) all fit.
 */
export type BuildIdentity = {
  id: number;
  catalogue_name: CatalogueName;
  status?: PublicBuildStatus;
  details_need_verification?: boolean | null;
  given_name?: string | null;
  preview: PublicBuildPreview | null;
  creators?: PublicBuildCreator[];
};

export const holderBuild = (
  holder: Omit<BuildIdentity, "id"> & { build_id: number },
): BuildIdentity => ({
  ...holder,
  id: holder.build_id,
});

type NamedBuild = Pick<
  BuildIdentity,
  "catalogue_name" | "given_name" | "status" | "details_need_verification"
>;

/**
 * A build's heading: the creator's name when it has one, else its catalogue name. `subtitle` is
 * the catalogue name under a creator's name, for screens about builds; screens about a record
 * already show the category and leave it out.
 */
export function buildLabelParts(build: NamedBuild, formal = false) {
  const name =
    build.given_name ??
    (formal ? build.catalogue_name.formal.first_line : build.catalogue_name.inline);
  const title =
    build.status === "pending" || build.status === "rejected"
      ? m.buildReviewLabel({ status: buildStatusLabel(build.status), name })
      : name;
  const subtitle = build.given_name == null ? null : build.catalogue_name.inline;
  return { title, subtitle, needsVerification: build.details_need_verification === true };
}

/** A build's heading as plain text, where its opening shows nearby or would only confuse a list. */
export const buildTitle = (build: NamedBuild): string => buildLabelParts(build).title;

/**
 * Text equivalent for selectors, image descriptions, and other string-only contexts. A catalogue
 * name is followed by the opening it leaves out, since similar doors otherwise read the same.
 */
export const buildName = (build: NamedBuild): string =>
  build.given_name == null
    ? withOpening(build.catalogue_name, buildTitle(build))
    : buildTitle(build);

export const buildHref = (id: number): string => buildRoute({ id }).href();

type RecordLink = { record_id: number; catalogue_name: CatalogueName; edition: Edition };
type ScopedRecordLink = RecordLink & { release?: { version_id: number } | null };

/**
 * A record's unlocalized path: its edition's catalogue, its ID, then its name as a slug for people
 * reading the URL. Only the ID identifies the record; the record page redirects a stale slug or
 * the wrong edition to this path.
 */
function recordSlug(record: RecordLink) {
  return record.catalogue_name.inline
    .normalize("NFKD")
    .replaceAll(/\p{M}/gu, "")
    .toLowerCase()
    .replaceAll(/[^a-z0-9]+/g, "-")
    .replaceAll(/^-|-$/g, "");
}

export const recordDestination = (record: RecordLink) =>
  recordDetailRoute(record.edition, record.record_id, recordSlug(record));

export const recordReportHref = (record: RecordLink): string =>
  recordReportRoute(record.edition, record.record_id, recordSlug(record)).href();

/** The listing's scope, or the release the result names. */
const scopeOf = (record: ScopedRecordLink, recordScope?: RecordScope): RecordScope =>
  recordScope?.edition === record.edition
    ? recordScope
    : { edition: record.edition, scope: String(record.release?.version_id ?? "all_time") };

/** Open the record at the listing's scope, or at the release the result names. */
export const recordHref = (record: ScopedRecordLink, recordScope?: RecordScope): string =>
  recordDestination(record).href({}, { recordScope: scopeOf(record, recordScope) });

export const editionLabel = compatibilityEdition;

/** A release's number without its edition, such as 1.21.5. */
export const releaseNumber = (release: Omit<MinecraftVersion, "edition">): string =>
  release.label ?? `${release.major}.${release.minor}.${release.patch}`;

/**
 * Consecutive releases as one span. A span reaching the newest release reads as open-ended
 * ("1.21.0+") unless `exact`, which test results use because they cover only the listed releases.
 */
export function releaseRangeText(range: ReleaseRange, exact = false): string {
  const [first, last] = [releaseNumber(range.first), releaseNumber(range.last)];
  if (range.through_newest === true && !exact) return m.buildReleasesOnward({ first });
  return first === last ? first : m.buildReleaseRange({ first, last });
}

/** Where a build works, one line per edition, such as "Java 1.21.5+". */
export function buildVersionLines(
  build: Pick<PublicBuildSummary, "version_ranges" | "version_spec" | "compatibility">,
): string[] {
  const entries = build.compatibility?.editions ?? [];
  if (entries.length === 0 && build.version_ranges.length === 0)
    return build.version_spec != null && build.version_spec !== "" ? [build.version_spec] : [];
  const fallback = [...new Set(build.version_ranges.map((range) => range.first.edition))].map(
    (edition) => ({ edition, claims: [] }),
  );
  return (entries.length > 0 ? entries : fallback).map((entry) => {
    const known = build.version_ranges.filter((range) => range.first.edition === entry.edition);
    return known.length > 0
      ? m.buildEditionReleases({
          edition: editionLabel(entry.edition),
          releases: formatList(known.map((range) => releaseRangeText(range))),
        })
      : editionSummary(entry);
  });
}

/** The builds credited under a name, whoever owns them. */
export const creditedNameHref = (name: string): string => creditedNameRoute({ name }).href();

export function metadataHref(hit: MetadataSearchEntry): string | undefined {
  if (hit.slug != null) return tagRoute({ slug: hit.slug }).href();
  return hit.metadata_kind === "creator" ? creditedNameHref(hit.title) : undefined;
}

export type LinkPreviewKind = "build" | "record" | "tag" | "creator" | "name";

/**
 * The hover card a reference to a build, record, tag or creator shows, for a link's
 * `hoverCard`. A link that is the item itself, such as a card or row, shows none.
 */
export const linkPreview = {
  build: (id: number) => hoverCard("build", id),
  record: (record: ScopedRecordLink, recordScope?: RecordScope) =>
    hoverCard("record", `${String(record.record_id)}:${scopeOf(record, recordScope).scope}`),
  tag: (tag: { slug: string }) => hoverCard("tag", tag.slug),
  creator: (creator: Pick<PublicBuildCreator, "name" | "account_id">) =>
    creator.account_id == null
      ? hoverCard("name", creator.name)
      : hoverCard("creator", creator.account_id),
};

/** A tag chip's link and hover card; only pattern and restriction tags have a page. */
export const officialTagLink = (tag: { kind: string; slug: string }) => ({
  href: officialTagRoute(tag)?.href(),
  hoverCard: linkPreview.tag(tag),
});

/** Tag names as list parts, each linked to the tag among `links` that has its name. */
export function tagListParts(names: string[], links: readonly TagLink[] = []) {
  return formatListParts(names).map(({ type, value }) => {
    const tag = type === "element" ? links.find((link) => link.name === value) : undefined;
    return { text: value, ...(tag && officialTagLink(tag)) };
  });
}

/** The owner's page once someone owns the credit, otherwise the credited name's. */
export const creatorHref = (creator: Pick<PublicBuildCreator, "name" | "account_id">): string =>
  creator.account_id == null
    ? creditedNameHref(creator.name)
    : creatorRoute({ id: creator.account_id }).href();

/**
 * The preview URL when it is safe to show: HTTPS or same-origin. The API should never send
 * others, but it is untrusted input.
 */
export function previewUrl(preview: { url: string } | null): string | null {
  const url = preview?.url;
  if (url === undefined) return null;
  if (url.startsWith("/") && !url.startsWith("//")) return url;
  return URL.canParse(url) && url.startsWith("https://") ? url : null;
}

// Uploads are kept in their original container; only these play in every current browser.
const PLAYABLE_VIDEO_TYPES = new Set(["video/mp4", "video/webm"]);

/**
 * How the gallery shows one media item, or null when only a link can: an untrusted URL, or a
 * video that is neither a playable upload nor a known host's player. Missing sizes are
 * estimates the gallery tolerates.
 */
export function galleryItem(media: BuildMedia) {
  const thumb = previewUrl({ url: media.thumbnail_url ?? "" });
  if (media.kind !== "video") {
    const src = previewUrl(media);
    if (src === null) return null;
    const size = { width: media.width ?? 1600, height: media.height ?? 1000 };
    return { kind: "image" as const, src, thumb: thumb ?? src, ...size };
  }
  const embed = previewUrl({ url: media.embed_url ?? "" });
  const playable = PLAYABLE_VIDEO_TYPES.has(media.content_type ?? "");
  const src = embed ?? (playable ? previewUrl(media) : null);
  if (src === null) return null;
  const size = { width: media.width ?? 1600, height: media.height ?? 900 };
  return { kind: embed === null ? ("video" as const) : ("embed" as const), src, thumb, ...size };
}

export function buildShareImage(build: NamedBuild & Pick<BuildIdentity, "preview">) {
  const { preview } = build;
  const src = previewUrl(preview);
  if (preview === null || src === null) return undefined;
  const alt = m.buildPreviewAlt({ title: buildName(build) });
  // A video's preview is a still of another size than the video it reports.
  const { kind, width, height } = preview;
  return kind === "video" || width == null || height == null
    ? { src, alt }
    : { src, alt, width, height };
}

/** A creator's share card text: their build count and how many hold records, then any bio. */
export function creatorShareDescription(stats: CreatorStats, bio?: string | null): string {
  return [
    m.buildsCount({ count: stats.build_count }),
    stats.record_builds > 0 && m.creatorShareRecordBuilds({ count: stats.record_builds }),
    bio,
  ]
    .filter(Boolean)
    .join(" · ");
}

export function buildSize({
  width,
  height,
  depth,
}: PublicBuildDimensions | ExpansionBuildDimensions): string {
  const unknown = m.buildDimensionUnknown();
  return m.buildSize({
    width: width ?? unknown,
    height: height ?? unknown,
    depth: depth ?? unknown,
  });
}

/**
 * A configuration's opening as the submitter's axis formulas, such as "(2n+1) × 3", or null
 * when none is known. Compound formulas get parentheses so "×" cannot bind into them, unknown
 * axes show "?", and a depth of 1 is left out as in door names.
 */
export function openingFormula({
  opening_width,
  opening_height,
  opening_depth,
}: ExpansionBranch): string | null {
  const axes = [opening_width, opening_height, opening_depth];
  if (axes.every((axis) => axis == null)) return null;
  const shown = opening_depth == null || opening_depth === "1" ? axes.slice(0, 2) : axes;
  return shown
    .map((axis) => (axis == null ? "?" : /.[-+−*/]/u.test(axis) ? `(${axis})` : axis))
    .join(" × ");
}

/** The bounding volume in blocks, or null while any side is unknown. */
export function buildVolume({ width, height, depth }: PublicBuildDimensions): number | null {
  return width === null || height === null || depth === null ? null : width * height * depth;
}

/** The volume used for catalogue sorting, including volume-only builds. */
export function catalogueVolume(build: PublicBuildSummary): string | null {
  const volume = build.volume === undefined ? buildVolume(build.dimensions) : build.volume;
  return volume === null
    ? null
    : measurement(m.buildBlocks({ count: volume }), build.volume_approximate);
}

export const measurement = (value: string, approximate?: boolean): string =>
  approximate ? m.buildApproximateMeasurement({ value }) : value;

export const categoryLabel = (category: BuildCategory): string =>
  category === "Other"
    ? m.buildCategoryOther()
    : buildKindLabel(category.toLowerCase() as Lowercase<Exclude<BuildCategory, "Other">>);

/**
 * A timing in game ticks for `Timestamp`, with the other unit on hover, or "Unknown" text
 * when it is missing. `unit` defaults to the one that suits this timing alone; pass the
 * unit of the group it is shown in.
 */
export function timing(
  ticks: number | null,
  unit = timeUnit([ticks]),
  approximate?: boolean,
): TimeText | string {
  if (ticks === null) return m.buildTimingUnknown();
  const seconds = ticks / TICKS_PER_SECOND;
  return {
    label: measurement(durationText(ticks, unit), approximate),
    title:
      unit === "seconds" ? m.buildSecondsInTicks({ ticks }) : m.buildTicksInSeconds({ seconds }),
    datetime: `PT${seconds}S`,
  };
}

/**
 * How many holders a screen lists, one per line, before summarising the rest as "N more".
 * Ties are rare, so a list this long fits nearly every record whole.
 */
export const HOLDER_LIMIT = 6;

/** The timings a build kind ranks by, in priority order: frontier points list theirs in it. */
export const timingMethods = (kind: BuildKind) =>
  kind === "extender"
    ? (["retraction", "extension", "retraction_reset", "extension_reset"] as const)
    : ([
        "opening",
        "opening_visible",
        "closing",
        "closing_visible",
        "opening_reset",
        "closing_reset",
      ] as const);

/** A record's size, such as "3x3" or "Length 4"; one without a size uses its full name. */
export function seriesSizeLabel({
  door_opening: opening,
  length,
  catalogue_name,
}: Pick<PublicRecordSummary, "door_opening" | "length" | "catalogue_name">): string {
  if (opening != null) return doorOpeningName(opening.width, opening.height, opening.depth);
  if (length != null) return m.recordsSeriesLength({ length });
  return catalogue_name.inline;
}

/**
 * Which timing a frontier point beats the previous point on, as an index into its build kind's
 * `timingMethods`: 0 when it is faster, later when it ties on the first timing, and -1 for the
 * first point. `text` says what a later timing saved, such as "Closing 2 gt faster".
 */
export function frontierTiebreak(
  kind: BuildKind,
  point: { timings: (number | null)[] },
  previous: { timings: (number | null)[] } | undefined,
): { decisive: number; text?: string } {
  if (previous === undefined) return { decisive: -1 };
  const decisive = point.timings.findIndex((ticks, i) => ticks !== previous.timings[i]);
  const before = previous.timings[decisive];
  const after = point.timings[decisive];
  if (decisive <= 0 || after == null) return { decisive };
  const fact = recordFactLabel(timingMethods(kind)[decisive] ?? timingMethods(kind)[0]);
  return {
    decisive,
    text:
      before == null
        ? m.recordFrontierMeasured({ fact })
        : m.recordFrontierSaved({ fact, amount: durationText(before - after) }),
  };
}

/** A value from `timing` or `recordMeasurements` as plain text, for messages and table sorting. */
export const valueText = (value: TimeText | string): string =>
  typeof value === "string" ? value : value.label;

// Record metrics and record preview deltas share these keys.
const METRIC_FACTS = {
  opening_time: "opening",
  visible_opening_time: "opening_visible",
  closing_time: "closing",
  visible_closing_time: "closing_visible",
  opening_reset_time: "opening_reset",
  closing_reset_time: "closing_reset",
  retraction_time: "retraction",
  extension_time: "extension",
  retraction_reset_time: "retraction_reset",
  extension_reset_time: "extension_reset",
  volume: "fixed_volume",
  completion_at: "completion_at",
} as const satisfies Record<string, RecordFact>;
type MetricKey = keyof typeof METRIC_FACTS;
const TIMINGS = Object.keys(METRIC_FACTS).filter((key) => key.endsWith("_time")) as MetricKey[];

const isMetricKey = (key: string): key is MetricKey => Object.hasOwn(METRIC_FACTS, key);

/** A metric key such as `opening_time` as its fact label; unknown keys read as words. */
export function metricLabel(key: string): string {
  if (isMetricKey(key)) return recordFactLabel(METRIC_FACTS[key]);
  const words = key.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/**
 * A raw metric value with its unit, such as `8 gt` or `64 blocks`. Timings shown together
 * pass their shared `time` unit.
 */
export function metricValue(value: number | string, unit: string, time?: TimeUnit): string {
  if (typeof value === "string") return value;
  if (unit === "game_ticks") return durationText(value, time);
  if (unit === "blocks") return m.buildBlocks({ count: value });
  return String(value);
}

/** One deciding metric, shaped for `StatGroup`. */
export type Measurement = { key: string; label: string; value: TimeText | string };

/**
 * The metrics that decide a record, headline first: the completion date for "first", the
 * volume for "smallest", the first timing the record measures for "fastest", and both for
 * the combined criteria in the order they are compared ("fastest smallest" ranks by volume
 * first).
 */
export function recordMeasurements(record: {
  criterion: RecordCriterion;
  metrics?: Record<string, RecordMetric>;
}): Measurement[] {
  const metrics = record.metrics ?? {};
  const measure = (key: MetricKey | undefined): Measurement[] => {
    const metric = key === undefined ? undefined : metrics[key];
    if (key === undefined || metric === undefined) return [];
    const value =
      typeof metric.value === "number" && metric.unit === "game_ticks"
        ? timing(metric.value)
        : metric.display;
    return [{ key, label: metricLabel(key), value }];
  };
  const speed = measure(TIMINGS.find((key) => metrics[key] !== undefined));
  const volume = measure("volume");
  switch (record.criterion) {
    case "frontier": {
      return [];
    }
    case "first": {
      return measure("completion_at");
    }
    case "smallest": {
      return volume;
    }
    case "fastest": {
      return speed;
    }
    case "fastest_smallest": {
      return [...volume, ...speed];
    }
    case "smallest_fastest": {
      return [...speed, ...volume];
    }
  }
}

/** The text a catalogue `DataTable` needs; catalogue tables never group rows. */
export const tableLabels = () => ({
  expand: m.catalogueTableExpand(),
  collapse: m.catalogueTableCollapse(),
  visibility: {
    menu: m.catalogueTableColumns(),
    show: (column: string) => m.catalogueTableShow({ column }),
    hide: (column: string) => m.catalogueTableHide({ column }),
  },
});

/** "Waiting 3 days" since `date`, for items in the review queue. */
export const waitingSince = (date: string): string =>
  m.reviewWaiting({ days: Math.max(0, Math.floor((Date.now() - Date.parse(date)) / 86_400_000)) });

const collectionVisibilityLabels = {
  private: m.collectionPrivate,
  unlisted: m.collectionUnlisted,
  public: m.collectionPublic,
} satisfies Record<CollectionVisibility, () => string>;
export const collectionVisibilityLabel = (visibility: CollectionVisibility): string =>
  collectionVisibilityLabels[visibility]();
