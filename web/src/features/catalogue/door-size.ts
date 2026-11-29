import type { DoorSizeCount, OpeningShape } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import { openingShapeLabel } from "@/locales/vocabulary.gen";

/**
 * Door opening bounds in blocks, keyed by their URL parameters. Null leaves a bound open, so a
 * size with every field null keeps every door. Depth stays open unless the visitor sets it.
 */
export type DoorSize = {
  min_width: number | null;
  max_width: number | null;
  min_height: number | null;
  max_height: number | null;
  min_depth: number | null;
  max_depth: number | null;
  shape: OpeningShape | null;
};

export const ANY_DOOR_SIZE: DoorSize = {
  min_width: null,
  max_width: null,
  min_height: null,
  max_height: null,
  min_depth: null,
  max_depth: null,
  shape: null,
};

/** The URL parameters a size owns, for a form that replaces them. */
export const DOOR_SIZE_FIELDS = Object.keys(ANY_DOOR_SIZE) as (keyof DoorSize)[];

export const OPENING_SHAPES = ["square", "wide", "tall"] as const satisfies readonly OpeningShape[];

const AXES = ["width", "height", "depth"] as const;
type Axis = (typeof AXES)[number];

/** An opening of exactly `width` by `height`, any depth unless `depth` is given. */
function exactDoorSize(width: number, height: number, depth: number | null = null): DoorSize {
  return {
    ...ANY_DOOR_SIZE,
    min_width: width,
    max_width: width,
    min_height: height,
    max_height: height,
    min_depth: depth,
    max_depth: depth,
  };
}

/**
 * The size named by the query. Bounds that are not positive whole numbers are ignored, and a
 * minimum above its maximum is swapped, so a hand-edited URL still lists something.
 */
export function readDoorSize(params: URLSearchParams): DoorSize {
  const bound = (key: string) => {
    const value = params.get(key) ?? "";
    return /^[1-9]\d{0,8}$/.test(value) ? Number(value) : null;
  };
  const size = { ...ANY_DOOR_SIZE };
  for (const axis of AXES) {
    const [low, high] = [bound(`min_${axis}`), bound(`max_${axis}`)];
    const swap = low !== null && high !== null && low > high;
    size[`min_${axis}`] = swap ? high : low;
    size[`max_${axis}`] = swap ? low : high;
  }
  size.shape = OPENING_SHAPES.find((shape) => shape === params.get("shape")) ?? null;
  return size;
}

export function isAnyDoorSize(size: DoorSize): boolean {
  return Object.values(size).every((value) => value === null);
}

/** The API's query parameters for `size`. */
export function doorSizeQuery(size: DoorSize) {
  const value = (bound: number | null) => bound ?? undefined;
  return {
    door_width_min: value(size.min_width),
    door_width_max: value(size.max_width),
    door_height_min: value(size.min_height),
    door_height_max: value(size.max_height),
    door_depth_min: value(size.min_depth),
    door_depth_max: value(size.max_depth),
    door_shape: size.shape ?? undefined,
  };
}

/** An opening to pick, with how many listed categories it keeps. */
export type DoorSizeChoice = { size: DoorSize; label: string; categories: number };

/**
 * The openings in `counts`, which the API sorts smallest first: each width by height of any
 * depth, followed by each of its deeper openings on its own.
 */
export function doorSizeChoices(counts: DoorSizeCount[]): DoorSizeChoice[] {
  const choices: DoorSizeChoice[] = [];
  const areas = new Map<string, DoorSizeChoice>();
  for (const { width, height, depth, categories } of counts) {
    let area = areas.get(`${width}x${height}`);
    if (area === undefined) {
      area = {
        size: exactDoorSize(width, height),
        label: doorOpeningName(width, height),
        categories: 0,
      };
      areas.set(`${width}x${height}`, area);
      choices.push(area);
    }
    area.categories += categories;
    if (depth > 1)
      choices.push({
        size: exactDoorSize(width, height, depth),
        label: doorOpeningName(width, height, depth),
        categories,
      });
  }
  return choices;
}

/**
 * The most common openings of any depth, smallest first. Doors cluster on a few square sizes,
 * so these cover most visits while the rest stay one panel away.
 */
export function commonDoorSizes(choices: DoorSizeChoice[], limit = 6): DoorSizeChoice[] {
  const areas = choices.filter((choice) => choice.size.min_depth === null);
  const common = new Set(areas.toSorted((a, b) => b.categories - a.categories).slice(0, limit));
  return areas.filter((choice) => common.has(choice));
}

/** An exact opening as catalogue names write it: "3×3", or "3×3×2" when deeper than 1. */
function doorOpeningName(width: number, height: number, depth: number | null = null): string {
  return depth === null || depth === 1
    ? m.doorSizeExact({ width, height })
    : m.doorSizeExactDeep({ width, height, depth });
}

function axisLabel(size: DoorSize, axis: Axis): string | null {
  const [low, high] = [size[`min_${axis}`], size[`max_${axis}`]];
  if (low !== null && low === high) return m.doorSizeExactly({ value: low });
  if (low !== null && high !== null) return m.doorSizeBetween({ min: low, max: high });
  if (low !== null) return m.doorSizeAtLeast({ min: low });
  if (high !== null) return m.doorSizeAtMost({ max: high });
  return null;
}

function boundsLabel(size: DoorSize): string | null {
  const { min_width: width, min_height: height, min_depth: depth } = size;
  const exact = (axis: Axis) => size[`min_${axis}`] === size[`max_${axis}`];
  if (width !== null && height !== null && exact("width") && exact("height") && exact("depth"))
    return doorOpeningName(width, height, depth);
  const [wide, high, deep] = [
    axisLabel(size, "width"),
    axisLabel(size, "height"),
    axisLabel(size, "depth"),
  ];
  const any = m.doorSizeAnyAxis();
  if (wide === null && high === null)
    return deep === null ? null : m.doorSizeDepthOnly({ depth: deep });
  if (deep === null) return m.doorSizeArea({ width: wide ?? any, height: high ?? any });
  return m.doorSizeVolume({ width: wide ?? any, height: high ?? any, depth: deep });
}

/** A short name for `size`, such as "3×3", "4–8 × any, Square", or "Square". */
export function doorSizeLabel(size: DoorSize): string {
  const bounds = boundsLabel(size);
  if (size.shape === null) return bounds ?? m.doorSizeAny();
  const shape = openingShapeLabel(size.shape);
  return bounds === null ? shape : m.doorSizeWithShape({ size: bounds, shape });
}
