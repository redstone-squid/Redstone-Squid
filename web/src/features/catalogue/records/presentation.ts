import { recordDetailRoute } from "@/navigation/records";
import * as m from "@/locales/messages.gen";
import { releaseNumber } from "@/features/catalogue/releases";
import { doorOpeningName } from "@/features/catalogue/filters/door-opening";
import {
  type Edition,
  type RecordScope,
  openingRecordRoute,
  recordReportRoute,
  multiSizeRecordRoute,
} from "./records-route";
import type {
  BuildKind,
  CatalogueName,
  CategorySearch,
  NoHolderReason,
  OpeningRecord,
  RecordView,
  PublicRecordSummary,
  RecordCriterion,
  RecordRelease,
  RecordVariantEntry,
  VolumeRange,
} from "@/generated/types.gen";
import { lowercase } from "@/navigation/query";
import { durationText } from "@/locales/durations";
import { recordCriterionLabel, recordFactLabel } from "@/locales/vocabulary.gen";

type RecordLink = { record_id: number; catalogue_name: CatalogueName; edition: Edition };
export type ScopedRecordLink = RecordLink & { release?: RecordRelease | null };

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

/** The page of a record that covers many sizes, which has its own IDs. */
export const multiSizeDestination = (record: RecordLink) =>
  multiSizeRecordRoute(record.edition, record.record_id, recordSlug(record));

export const recordReportHref = (record: RecordLink): string =>
  recordReportRoute(record.edition, record.record_id, recordSlug(record)).href();

/** The listing's scope, or the release the result names. */
export const scopeOf = (record: ScopedRecordLink, recordScope?: RecordScope): RecordScope =>
  recordScope?.edition === record.edition
    ? recordScope
    : {
        edition: record.edition,
        scope: record.release == null ? "all_time" : releaseNumber(record.release),
      };

/** Open the record at the listing's scope, or at the release the result names. */
export const recordHref = (record: ScopedRecordLink, recordScope?: RecordScope): string =>
  recordDestination(record).href({}, { recordScope: scopeOf(record, recordScope) });

/** A door record's page when Squid publishes it, and otherwise the page of its opening. */
export function openingRecordHref(record: OpeningRecord, recordScope: RecordScope): string {
  const { category, criterion, catalogue_name, record_id } = record;
  if (record.published && record_id !== null)
    return recordDestination({ record_id, catalogue_name, edition: category.edition }).href(
      {},
      { recordScope },
    );
  return openingHref(category, criterion, recordScope);
}

/** The page of a door category at its opening, which leads to the record's own once it has one. */
export function openingHref(
  category: CategorySearch,
  criterion: OpeningRecord["criterion"],
  recordScope: RecordScope,
): string {
  // Doors are one block deep unless an address says otherwise.
  const opening = (category.opening ?? "").replace(/^(\d+x\d+)x1$/, "$1");
  const orientation = category.door_orientation ?? "Door";
  return openingRecordRoute(category.edition, opening).href(
    {
      query: {
        door_type: orientation === "Door" ? undefined : lowercase(orientation),
        pattern: category.pattern_slug,
        restriction: category.restriction_slug,
        criterion: criterion === "smallest" || criterion === "frontier" ? undefined : criterion,
      },
    },
    { recordScope },
  );
}

/** Whether a record's page shows its category's other sizes: it is a door's, decided on volume. */
export const comparesSizes = ({
  criterion,
  contenders,
}: Pick<RecordView, "criterion" | "contenders">): boolean =>
  criterion === "smallest" &&
  contenders?.category === "door" &&
  contenders.opening != null &&
  (contenders.pattern_slug ?? []).length > 0;

/** Why nobody holds a record at an opening. */
export const noHolderText = (reason: NoHolderReason): string =>
  ({
    no_door: m.recordOpeningNoDoor,
    unknown_limits: m.recordOpeningUnknownLimits,
    unknown_measurement: m.recordOpeningUnknownMeasurement,
  })[reason]();

/** A door's volume over a range of sizes. */
export function volumeText({ minimum, maximum }: VolumeRange): string {
  if (maximum === null) return m.recordsSpanFrom({ size: m.buildBlocks({ count: minimum }) });
  return minimum === maximum
    ? m.buildBlocks({ count: minimum })
    : m.recordsVolumeBetween({ minimum, maximum });
}

/** What sets a variant apart from the `lead` it is listed under: its restrictions, its release, or both. */
export function variantLabel(variant: RecordVariantEntry, lead: ScopedRecordLink): string {
  const { formal, inline } = variant.catalogue_name;
  const own = lead.catalogue_name.formal;
  const name =
    formal.first_line !== own.first_line
      ? inline
      : formal.second_line === own.second_line
        ? null
        : (formal.second_line ?? inline);
  const release = variant.release && releaseNumber(variant.release);
  const leadRelease = lead.release ? releaseNumber(lead.release) : null;
  const scope = release === leadRelease ? null : (release ?? m.buildsScopeAnyVersion());
  const parts = [name, scope].filter((part) => part !== null);
  return parts.length === 0 ? inline : parts.join(" · ");
}

/**
 * How many holders a screen lists, one per line, before summarising the rest as "N more".
 * Ties are rare, so a list this long fits nearly every record whole.
 */
export const HOLDER_LIMIT = 6;

/** A criterion as the records page calls it, which names the frontier for what is on it. */
export const criterionName = (criterion: RecordCriterion): string =>
  criterion === "frontier" ? m.recordsCriterionFrontier() : recordCriterionLabel(criterion);

/** The timings a build kind ranks by, in priority order: frontier points list theirs in it. */
export const timingMethods = (kind: BuildKind) =>
  kind === "flying_machine"
    ? (["speed"] as const)
    : kind === "extender"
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
