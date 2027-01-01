import * as m from "@/locales/messages.gen";
import type { RecordCriterion, RecordFact, RecordMetric } from "@/generated/types.gen";
import { TICKS_PER_SECOND, type TimeUnit, durationText, timeUnit } from "@/locales/durations";
import { recordFactLabel } from "@/locales/vocabulary.gen";
import type { TimeText } from "@/ui/content/types";

export const measurement = (value: string, approximate?: boolean): string =>
  approximate ? m.buildApproximateMeasurement({ value }) : value;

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
  speed: "speed",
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
  if (unit === "blocks_per_second") return m.buildSpeedValue({ speed: value });
  if (unit === "blocks") return m.buildBlocks({ count: value });
  if (unit === "blocks_per_tile") return m.recordBlocksPerTile({ count: value });
  return String(value);
}

/**
 * One timing of a frontier point. A flying machine's is its game ticks per block, which reads as
 * a speed.
 */
export const frontierTiming = (fact: RecordFact, value: number, unit?: TimeUnit): string =>
  fact === "speed"
    ? metricValue(Number((TICKS_PER_SECOND / value).toFixed(2)), "blocks_per_second")
    : durationText(value, unit);

/** One deciding metric, shaped for `StatGroup`. */
export type Measurement = { key: string; label: string; value: TimeText | string };

type Decided = { criterion: RecordCriterion; metrics?: Record<string, RecordMetric> };

/**
 * The metrics that decide a record, headline first: the completion date for "first", the
 * volume for "smallest", the first timing the record measures for "fastest", and both for
 * the combined criteria in the order they are compared ("fastest smallest" ranks by volume
 * first).
 */
export function decidingMetrics({
  criterion,
  metrics = {},
}: Decided): { key: MetricKey; metric: RecordMetric }[] {
  const speed = [...TIMINGS, "speed" as const].find((key) => metrics[key] !== undefined);
  const keys: Record<RecordCriterion, (MetricKey | undefined)[]> = {
    frontier: [],
    first: ["completion_at"],
    smallest: ["volume"],
    fastest: [speed],
    fastest_smallest: ["volume", speed],
    smallest_fastest: [speed, "volume"],
  };
  return keys[criterion].flatMap((key) => {
    const metric = key === undefined ? undefined : metrics[key];
    return key === undefined || metric === undefined ? [] : [{ key, metric }];
  });
}

/** The deciding metrics of `decidingMetrics` as labelled values. */
export const recordMeasurements = (record: Decided): Measurement[] =>
  decidingMetrics(record).map(({ key, metric }) => ({
    key,
    label: metricLabel(key),
    value:
      typeof metric.value === "number" && metric.unit === "game_ticks"
        ? timing(metric.value)
        : metric.display,
  }));
