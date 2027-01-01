import type { FlightStart, Launch, LaunchStep } from "@/generated/types.gen";
import { formatList } from "./format";
import * as m from "./messages.gen";

function actionText({ action, position: [x, y, z], duration }: LaunchStep): string {
  if (action === "update") return m.buildLaunchUpdate({ x, y, z });
  const ticks = duration ?? 0;
  return ticks === 0 ? m.buildLaunchFlick({ x, y, z }) : m.buildLaunchPower({ x, y, z, ticks });
}

/** A launch's steps as sentences, with the time of each unless they all happen at once. */
export function launchSteps({ steps }: Launch): string[] {
  const timed = steps.some(({ tick }) => tick !== steps[0]?.tick);
  return steps.map((step) =>
    timed ? m.buildLaunchAt({ ticks: step.tick, step: actionText(step) }) : actionText(step),
  );
}

/** "To fly east", or null when no engine has tried the launch. */
export function launchHeading({ displacement }: FlightStart): string | null {
  if (displacement === null) return null;
  const [x, y, z] = displacement;
  const directions = [
    ...(x === 0 ? [] : [x > 0 ? m.buildDirectionEast() : m.buildDirectionWest()]),
    ...(y === 0 ? [] : [y > 0 ? m.buildDirectionUp() : m.buildDirectionDown()]),
    ...(z === 0 ? [] : [z > 0 ? m.buildDirectionSouth() : m.buildDirectionNorth()]),
  ];
  return m.buildLaunchToward({ direction: formatList(directions) });
}

/** Every way to start a machine, a line each, or null when there is none. */
export const launchesText = (launches: Launch[]): string | null =>
  launches.length === 0
    ? null
    : launches.map((launch) => launchSteps(launch).join("; ")).join("\n");
