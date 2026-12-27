import type { RecordHolderChange } from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import type { TimeText } from "@/ui/content/types";
import { recordMeasurements, valueText } from "@/features/catalogue/measurements";

/** The holders the change added, and the ones it tied with or replaced. */
export function holderSides(change: RecordHolderChange) {
  const before = new Set(change.previous_holder_build_ids);
  const holders = change.holders ?? [];
  return {
    added: holders.filter((holder) => !before.has(holder.build_id)),
    others:
      change.kind === "joined_frontier"
        ? []
        : change.kind === "tied"
          ? holders.filter((holder) => before.has(holder.build_id))
          : (change.previous_holders ?? []),
  };
}

/**
 * Whether the new holder's deciding measurements beat the previous holder's. When they don't,
 * the previous holder left the record, such as after a correction, and the next best build
 * moved up.
 */
export function beatsPrevious(change: RecordHolderChange): boolean {
  // Lower wins for every measurement, and a later one only matters when the earlier ones tie.
  for (const { key } of recordMeasurements(change)) {
    const now = change.metrics?.[key]?.value;
    const before = change.previous_metrics?.[key]?.value;
    if (now === undefined || before === undefined) return false;
    if (now !== before) return now < before;
  }
  return false;
}

/** The headline measurement, with the one it beat. */
export function changeValue(change: RecordHolderChange): TimeText | string | undefined {
  const now = recordMeasurements(change)[0]?.value;
  const before = recordMeasurements({ ...change, metrics: change.previous_metrics })[0]?.value;
  if (now === undefined || before === undefined || !beatsPrevious(change)) return now;
  const [value, previous] = [valueText(now), valueText(before)];
  return value === previous ? now : m.recordsChangeValue({ value, previous });
}

/** Group changes that share a key, each group's shortest name first. */
export const groupChanges = (
  changes: RecordHolderChange[],
  key: (change: RecordHolderChange) => string,
): RecordHolderChange[][] =>
  Map.groupBy(changes, key)
    .values()
    .toArray()
    .map((group) =>
      group.toSorted((a, b) => a.catalogue_name.inline.length - b.catalogue_name.inline.length),
    );
