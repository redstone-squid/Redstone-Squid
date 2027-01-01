import type { MovementModeDetails } from "@/generated/types.gen";
import { formatNumber } from "./format";
import { getLocale } from "./locale";
import * as m from "./messages.gen";

/** One way a flying machine moves, from a build or a draft. */
type Movement = Pick<MovementModeDetails, "displacement" | "push_limit" | "pinhole_size"> & {
  /** Text when JavaScript cannot hold the number exactly. */
  cycle_time: number | string;
};

/** Numbers this large only say how large they are; one known machine repeats after 10¹³⁷ ticks. */
const LONG = 1e9;

function quantity(value: number): string {
  return formatNumber(
    getLocale(),
    value,
    value >= LONG || value < 1e-3
      ? { notation: "scientific", maximumFractionDigits: 1 }
      : Number.isInteger(value)
        ? {}
        : { maximumSignificantDigits: 3 },
  );
}

/** "2 b/s". Diagonal movement counts the blocks along each axis. */
export const speedText = ({ displacement, cycle_time }: Movement): string =>
  m.buildSpeedValue({
    speed: quantity(
      (20 * displacement.reduce((sum, blocks) => sum + Math.abs(blocks), 0)) / Number(cycle_time),
    ),
  });

/** "+1 X, −2 Y every 10 gt" */
export function stepText({ displacement, cycle_time }: Movement): string {
  const steps = displacement.flatMap((blocks, axis) =>
    blocks === 0
      ? []
      : [`${formatNumber(getLocale(), blocks, { signDisplay: "always" })} ${"XYZ"[axis] ?? ""}`],
  );
  return m.buildMovementStep({ steps: steps.join(", "), ticks: quantity(Number(cycle_time)) });
}

/** Everything known about a movement on one line. */
export const movementText = (movement: Movement): string =>
  [
    stepText(movement),
    speedText(movement),
    ...(movement.push_limit === null ? [] : [m.buildMovementPush({ blocks: movement.push_limit })]),
    ...(movement.pinhole_size === null
      ? []
      : [m.buildMovementPinhole({ blocks: movement.pinhole_size })]),
  ].join(" · ");
