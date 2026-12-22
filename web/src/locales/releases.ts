import { partition } from "es-toolkit";
import type { EditionClaims, ReleaseClaim } from "@/generated/types.gen";
import { formatList } from "./format";
import * as m from "./messages.gen";

export function claimLabel(claim: ReleaseClaim): string {
  const { first } = claim;
  let range = first;
  if (claim.kind === "from") range = m.buildReleasesOnward({ first });
  if (claim.kind === "between" && claim.last != null && claim.last !== first)
    range = m.buildReleaseRange({ first, last: claim.last });
  return claim.exclude ? m.draftCompatibilityExcept({ range }) : range;
}

export const compatibilityEdition = (edition: EditionClaims["edition"]) =>
  edition === "Java" ? m.recordsEditionJava() : m.recordsEditionBedrock();

/**
 * The release a build works from and the one it stops working in. Undefined when the claims say
 * something else, such as a range with an end or two separate ranges.
 */
export function claimSpan(claims: ReleaseClaim[]): { works?: string; breaks?: string } | undefined {
  const [breaks, works] = partition(claims, (claim) => claim.exclude === true);
  if (works[0]?.kind === "between" || works.length > 1 || breaks.length > works.length)
    return undefined;
  return { works: works[0]?.first, breaks: breaks[0]?.first };
}

/** What an edition's claims say, such as "Java 1.21.5+", or the edition alone without any. */
export function editionSummary({ edition, claims = [] }: EditionClaims): string {
  const name = compatibilityEdition(edition);
  const span = claimSpan(claims);
  if (span && span.works === undefined) return name;
  return m.buildEditionReleases({
    edition: name,
    releases: span
      ? formatList([
          m.buildReleasesOnward({ first: span.works ?? "" }),
          ...(span.breaks === undefined
            ? []
            : [
                m.draftCompatibilityExcept({
                  range: m.buildReleasesOnward({ first: span.breaks }),
                }),
              ]),
        ])
      : formatList(claims.map(claimLabel)),
  });
}
