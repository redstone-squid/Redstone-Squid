import { z } from "zod";
import { formatList } from "@/locales/format";
import * as m from "@/locales/messages.gen";

export const editions = ["Java", "Bedrock"] as const;
export type Edition = (typeof editions)[number];
export const claimKinds = ["exact", "from", "between"] as const;
const claim = z.object({
  kind: z.enum(claimKinds),
  first: z.string(),
  last: z.string().nullable().optional(),
  exclude: z.boolean().optional(),
});
const declaration = z.object({
  editions: z.array(z.object({ edition: z.enum(editions), claims: z.array(claim) })),
});
export type ReleaseClaim = z.infer<typeof claim>;
export type EditionClaims = z.infer<typeof declaration>["editions"][number];

export function readCompatibility(value: unknown): EditionClaims[] {
  return declaration.safeParse(value).data?.editions ?? [];
}

export function claimLabel(claim: ReleaseClaim): string {
  const { first } = claim;
  let range = first;
  if (claim.kind === "from") range = m.buildReleasesOnward({ first });
  if (claim.kind === "between" && claim.last != null)
    range = m.buildReleaseRange({ first, last: claim.last });
  return claim.exclude ? m.draftCompatibilityExcept({ range }) : range;
}

export const compatibilityEdition = (edition: Edition) =>
  edition === "Java" ? m.recordsEditionJava() : m.recordsEditionBedrock();

export function editionSummary({ edition, claims }: EditionClaims): string {
  if (claims.length === 0) return m.buildEditionUnknown({ edition: compatibilityEdition(edition) });
  return m.buildEditionReleases({
    edition: compatibilityEdition(edition),
    releases: formatList(claims.map(claimLabel)),
  });
}
