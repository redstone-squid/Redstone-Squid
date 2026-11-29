import * as m from "./messages.gen";

/** How a timing is shown. Mirrors `TimeUnit` in `squid/core/builds/application/durations.py`. */
export type TimeUnit = "game_ticks" | "seconds";

export const TICKS_PER_SECOND = 20;

/**
 * One unit for timings shown together, such as a table column or a build's headline, so they
 * stay comparable: game ticks, or seconds once any of them is longer than three seconds.
 */
export function timeUnit(values: Iterable<number | null>): TimeUnit {
  for (const value of values) {
    if (value !== null && value > 3 * TICKS_PER_SECOND) return "seconds";
  }
  return "game_ticks";
}

/** A timing in game ticks as text, in `unit` or else the unit that suits it alone. */
export function durationText(ticks: number, unit = timeUnit([ticks])): string {
  return unit === "seconds"
    ? m.buildSeconds({ seconds: ticks / TICKS_PER_SECOND })
    : m.buildTicks({ ticks });
}
