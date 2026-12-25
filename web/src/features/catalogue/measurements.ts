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
