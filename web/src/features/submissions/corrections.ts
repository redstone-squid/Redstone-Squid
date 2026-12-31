import type { BuildChanges, BuildDetail } from "@/generated/types.gen";
import { parseInteger } from "@/navigation/query";
import * as m from "@/locales/messages.gen";

/** The form of the measurements, which the Approve button outside it submits. */
export const MEASUREMENTS_FORM = "measurements";

/** A measurement a reviewer can correct beside the submission. Timings are in game ticks. */
type Measured = { name: string; label: string; value: number | null };
type MeasuredRow = { label: string; unit?: "blocks" | "game_ticks"; fields: Measured[] };

const SIDES = ["width", "height", "depth"] as const;
const sideLabels = {
  width: m.draftExpansionWidth,
  height: m.draftExpansionHeight,
  depth: m.draftExpansionDepth,
};

/**
 * The build's measurements that a reviewer can correct in place, by row. None for a door of more
 * than one size, whose own numbers are only an example's: those need the full editor.
 */
export function measuredRows(build: BuildDetail): MeasuredRow[] {
  const { details } = build;
  if ("form" in details && details.form.kind !== "fixed") return [];
  const size = (
    label: string,
    prefix: string,
    sides: Record<(typeof SIDES)[number], number | null>,
  ) => ({
    label,
    fields: SIDES.map((side) => ({
      name: `${prefix}${side}`,
      label: `${label}: ${sideLabels[side]()}`,
      value: sides[side],
    })),
  });
  const time = (label: string, name: string, value: number | null) => ({
    label,
    unit: "game_ticks" as const,
    fields: [{ name, label, value }],
  });
  return [
    size(m.buildDimensions(), "", build.dimensions),
    {
      label: m.catalogueVolume(),
      unit: "blocks",
      fields: [
        {
          name: "reported_volume",
          label: m.catalogueVolume(),
          value: build.reported_volume ?? null,
        },
      ],
    },
    ...("door_dimensions" in details
      ? [size(m.buildDoorSize(), "door_", details.door_dimensions)]
      : []),
    ...("extension_time" in details
      ? [
          time(m.buildExtension(), "extension_time", details.extension_time),
          time(m.buildRetraction(), "retraction_time", details.retraction_time),
        ]
      : [
          time(m.buildOpening(), "normal_opening_time", build.opening_time),
          time(m.buildClosing(), "normal_closing_time", build.closing_time),
        ]),
  ];
}

/**
 * Read the measurements a reviewer posted. `changes` holds only those that differ from `build`,
 * and is null when none do or one is not `valid`, a whole number or blank. `values` is the text as entered, for a form that has to show it again.
 */
export function corrections(
  build: BuildDetail | null,
  data: FormData,
): { changes: BuildChanges | null; values: Record<string, string>; valid: boolean } {
  const values: Record<string, string> = {};
  const next = new Map<string, number | null>();
  const changed = new Set<string>();
  let valid = true;
  for (const { name, value } of build ? measuredRows(build).flatMap(({ fields }) => fields) : []) {
    const entered = data.get(name);
    // A page without the form, such as the submission's own, leaves every measurement alone.
    if (typeof entered !== "string") continue;
    const text = entered.trim();
    values[name] = text;
    const number = text === "" ? null : parseInteger(text);
    if (number === undefined) {
      valid = false;
      continue;
    }
    next.set(name, number);
    if (number !== value) changed.add(name);
  }
  if (!valid || changed.size === 0) return { changes: null, values, valid };
  const sides = (prefix: string): [number | null, number | null, number | null] => [
    next.get(`${prefix}width`) ?? null,
    next.get(`${prefix}height`) ?? null,
    next.get(`${prefix}depth`) ?? null,
  ];
  const changedSize = (prefix: string) => SIDES.some((side) => changed.has(prefix + side));
  const details = {
    ...(changedSize("door_") ? { door_dimensions: sides("door_") } : {}),
    ...Object.fromEntries(
      [...changed].filter((name) => name.endsWith("_time")).map((name) => [name, next.get(name)]),
    ),
  };
  return {
    changes: {
      ...(changedSize("") ? { dimensions: sides("") } : {}),
      ...(changed.has("reported_volume")
        ? { reported_volume: next.get("reported_volume") ?? null }
        : {}),
      ...(Object.keys(details).length > 0 ? { details } : {}),
    },
    values,
    valid,
  };
}
