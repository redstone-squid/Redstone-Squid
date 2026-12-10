import type { EditionClaims, ReleaseClaim } from "@/generated/types.gen";
import { formatList } from "./format";
import * as m from "./messages.gen";

export function claimLabel(claim: ReleaseClaim): string {
  const { first } = claim;
  let range = first;
  if (claim.kind === "from") range = m.buildReleasesOnward({ first });
  if (claim.kind === "between" && claim.last != null)
    range = m.buildReleaseRange({ first, last: claim.last });
  return claim.exclude ? m.draftCompatibilityExcept({ range }) : range;
}

export const compatibilityEdition = (edition: EditionClaims["edition"]) =>
  edition === "Java" ? m.recordsEditionJava() : m.recordsEditionBedrock();

export function editionSummary({ edition, claims = [] }: EditionClaims): string {
  if (claims.length === 0) return m.buildEditionUnknown({ edition: compatibilityEdition(edition) });
  return m.buildEditionReleases({
    edition: compatibilityEdition(edition),
    releases: formatList(claims.map(claimLabel)),
  });
}
