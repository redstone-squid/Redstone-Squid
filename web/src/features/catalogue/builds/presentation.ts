import * as m from "@/locales/messages.gen";
import { previewUrl } from "./media";
import { measurement } from "@/features/catalogue/measurements";
import { editionLabel, releaseRangeText } from "@/features/catalogue/releases";
import type {
  BuildCategory,
  CatalogueName,
  ExpansionVariant,
  ExpansionBuildDimensions,
  PublicBuildCreator,
  PublicBuildDimensions,
  PublicBuildPreview,
  PublicBuildStatus,
  PublicBuildSummary,
} from "@/generated/types.gen";
import { formatList } from "@/locales/format";
import { withOpening } from "@/locales/openings";
import { editionSummary } from "@/locales/releases";
import { buildKindLabel, buildStatusLabel } from "@/locales/vocabulary.gen";
import { buildRoute } from "@/navigation/builds";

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

/** A build's page. An expandable door's page measures it at `opening`. */
export const buildHref = (
  id: number,
  opening?: readonly [number, number, number] | null,
  fragment?: string,
): string => {
  if (opening == null) return buildRoute({ id }).href({ fragment });
  const [width, height, depth] = opening;
  // One block deep is what the page assumes.
  return buildRoute({ id }).href({
    query: { width, height, depth: depth === 1 ? null : depth },
    fragment,
  });
};

/** Where a build works, one line per edition, such as "Java 1.21.5+". */
export function buildVersionLines(
  build: Pick<PublicBuildSummary, "version_ranges" | "compatibility">,
): string[] {
  return build.compatibility.editions.map((entry) => {
    const known = build.version_ranges.filter((range) => range.first.edition === entry.edition);
    return known.length > 0
      ? m.buildEditionReleases({
          edition: editionLabel(entry.edition),
          releases: formatList(known.map((range) => releaseRangeText(range))),
        })
      : editionSummary(entry);
  });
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
}: ExpansionVariant): string | null {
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

export const categoryLabel = (category: BuildCategory): string =>
  category === "Other"
    ? m.buildCategoryOther()
    : buildKindLabel(category.toLowerCase() as Lowercase<Exclude<BuildCategory, "Other">>);
