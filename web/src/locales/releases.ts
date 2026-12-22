import type { EditionClaims, ReleaseClaim } from "@/generated/types.gen";
import { formatList } from "./format";
import * as m from "./messages.gen";

/** Whether a claim covers later releases, as it does once it reached the newest when declared. */
export const carriesOn = (claim: ReleaseClaim): boolean =>
  claim.kind === "from" || (claim.onward === true && claim.exclude !== true);

export function claimLabel(claim: ReleaseClaim): string {
  const { first } = claim;
  let range = first;
  if (carriesOn(claim)) range = m.buildReleasesOnward({ first });
  else if (claim.kind === "between" && claim.last != null && claim.last !== first)
    range = m.buildReleaseRange({ first, last: claim.last });
  return claim.exclude ? m.draftCompatibilityExcept({ range }) : range;
}

export const compatibilityEdition = (edition: EditionClaims["edition"]) =>
  edition === "Java" ? m.recordsEditionJava() : m.recordsEditionBedrock();

/** What an edition's claims say, such as "Java 1.21.5+", or the edition alone without any. */
export function editionSummary({ edition, claims = [] }: EditionClaims): string {
  const name = compatibilityEdition(edition);
  return claims.length === 0
    ? name
    : m.buildEditionReleases({ edition: name, releases: formatList(claims.map(claimLabel)) });
}
