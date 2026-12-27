import * as m from "@/locales/messages.gen";
import type { MinecraftVersion, ReleaseRange } from "@/generated/types.gen";
import { compatibilityEdition } from "@/locales/releases";

export const editionLabel = compatibilityEdition;

/** A release's number without its edition, such as 1.21.5. */
export const releaseNumber = (release: Omit<MinecraftVersion, "edition">): string =>
  release.label ?? `${release.major}.${release.minor}.${release.patch}`;

/** Whether a query value is written as a release number. */
export const isReleaseNumber = (value: string): boolean =>
  /^(?:Beta )?\d{1,5}\.\d{1,5}(?:\.\d{1,5})?(?:_\d{1,5})?$/.test(value);

/**
 * Consecutive releases as one span. A span reaching the newest release reads as open-ended
 * ("1.21.0+") unless `exact`, which test results use because they cover only the listed releases.
 */
export function releaseRangeText(range: ReleaseRange, exact = false): string {
  const [first, last] = [releaseNumber(range.first), releaseNumber(range.last)];
  if (range.through_newest === true && !exact) return m.buildReleasesOnward({ first });
  return first === last ? first : m.buildReleaseRange({ first, last });
}
