import type {
  BuildDetail,
  DoorAtOpening,
  ExpandableSummary,
  OpeningAxisRange,
  PublicBuildDimensions,
  PublicBuildSummary,
} from "@/generated/types.gen";
import { describeSizes, doorOpeningName } from "@/features/catalogue/filters/door-opening";
import { measurement } from "@/features/catalogue/measurements";
import { durationText } from "@/locales/durations";
import * as m from "@/locales/messages.gen";
import { openingSummary } from "@/locales/openings";

/** Longer volume formulas crowd a list, and the build's page shows them. */
const FORMULA_LIMIT = 24;

const isRange = (side: OpeningAxisRange | null) => side?.minimum != null;
const isFixed = (side: OpeningAxisRange | null) =>
  side?.minimum != null && side.minimum === side.maximum;

/** One growing side, such as "2 wide and up", or "2 wide and up, limit unknown". */
function sideSizes(side: OpeningAxisRange, unit: (size: string) => string): string {
  const { minimum: first, maximum = null, unbounded, step } = side;
  if (first == null) return side.formula;
  const last = maximum === null ? null : (maximum - first) / (step ?? 1);
  const sizes = describeSizes({ first, step: step ?? 1, last }, unit);
  return maximum === null && unbounded !== true ? m.doorSizesLimitUnknown({ sizes }) : sizes;
}

/**
 * The openings an expandable door supports, one entry per side that grows. Its title already
 * names a side that stays the same.
 */
export function supportedSizes(
  { width, height, depth, variants }: ExpandableSummary,
  opening: PublicBuildSummary["catalogue_name"]["opening"],
): string[] {
  const wide = (size: string) => m.recordsSpanWide({ size });
  const high = (size: string) => m.recordsSpanHigh({ size });
  const deep = (size: string) => m.doorSizesDeep({ size });
  const sides = [width, height, ...(depth === null ? [] : [depth])];
  if (!sides.every((side) => isRange(side))) {
    if (opening != null) return [openingSummary(opening)];
    return [
      variants > 1 ? m.buildOpeningConfigurations({ count: variants }) : m.doorSizesUnknown(),
    ];
  }
  const growing = [
    { side: width, unit: wide },
    { side: height, unit: high },
    { side: depth, unit: deep },
  ].flatMap(({ side, unit }) => (side === null || isFixed(side) ? [] : [{ side, unit }]));
  const [first, second, ...others] = growing;
  if (first && second && others.length === 0 && first.side.formula === second.side.formula)
    return [sideSizes(first.side, (size) => m.recordsSpanSquare({ size }))];
  return growing.map(({ side, unit }) => sideSizes(side, unit));
}

const openingName = ([width, height, depth]: DoorAtOpening["opening"]) =>
  doorOpeningName(width, height, depth);

/** An expandable door at one opening, such as "At 5×3: 140 blocks". */
function atOpening(at: DoorAtOpening): string {
  const opening = openingName(at.opening);
  if (!at.supported) return m.doorSizesMightReach({ opening });
  return at.volume == null
    ? m.doorSizesVolumeUnknown({ opening })
    : m.doorSizesAt({ opening, volume: m.buildBlocks({ count: at.volume }) });
}

/**
 * What a list says about a door of more than one size: its measurements at the opening the list
 * is filtered to, else the sizes it supports, or one tile. Null for a door of one size.
 */
export function scalingFacts({
  scaling,
  catalogue_name: { opening },
}: PublicBuildSummary): string[] | null {
  if (scaling == null) return null;
  if (scaling.kind === "tileable") {
    const { width, height, volume, volume_approximate: approximate } = scaling;
    const blocks = volume === null ? null : m.buildBlocks({ count: volume });
    return [
      ...(width === null
        ? [m.doorSizesTiles()]
        : [
            height === null
              ? m.doorSizesTilesWide({ width })
              : m.doorSizesTilesOf({ size: doorOpeningName(width, height) }),
          ]),
      ...(blocks === null
        ? []
        : [m.doorSizesTileVolume({ blocks: measurement(blocks, approximate) })]),
    ];
  }
  if (!("variants" in scaling)) return null;
  if (scaling.at != null) {
    const { opening_time: time } = scaling.at;
    return [
      atOpening(scaling.at),
      ...(time == null ? [] : [m.buildOpensIn({ time: durationText(time) })]),
    ];
  }
  const { volume } = scaling;
  return [
    ...supportedSizes(scaling, opening),
    ...(volume === null || volume.length > FORMULA_LIMIT ? [] : [m.recordsSpanVolume({ volume })]),
  ];
}

/** A door's volume in blocks at the opening it is listed at, or at its only one. */
export const volumeHere = ({ scaling, volume }: PublicBuildSummary): number | null => {
  if (scaling?.kind === "tileable") return scaling.volume;
  if (scaling?.kind === "expandable") return scaling.at?.volume ?? null;
  return volume ?? null;
};

/** The opening an expandable door is listed at, which its page starts from. */
export const listedOpening = ({ scaling }: PublicBuildSummary) =>
  scaling != null && "at" in scaling ? scaling.at?.opening : undefined;

/** Which size the photos of a door of more than one size show, when that is known. */
export function exampleCaption({ details }: Pick<BuildDetail, "details">): string | null {
  if (!("form" in details) || details.form.kind === "fixed") return null;
  const { width, height, depth } = details.door_dimensions;
  if (width === null || height === null) return null;
  const tile = details.form.kind === "tileable" ? details.form.tile?.door_dimensions : null;
  const count = tile == null ? null : tileCount(details.door_dimensions, tile);
  return count === null
    ? m.doorSizesShownAt({ opening: doorOpeningName(width, height, depth) })
    : m.doorSizesShownWithTiles({ count });
}

/** How many tiles side by side make the opening, or null when they don't fit it evenly. */
function tileCount(opening: PublicBuildDimensions, tile: PublicBuildDimensions): number | null {
  if (opening.width === null || tile.width === null || tile.height !== opening.height) return null;
  return opening.width % tile.width === 0 ? opening.width / tile.width : null;
}
