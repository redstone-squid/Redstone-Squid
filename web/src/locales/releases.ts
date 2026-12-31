import type { VersionRange, VersionSpec } from "@/generated/types.gen";
import { formatList } from "./format";
import * as m from "./messages.gen";

export const editions = ["Java", "Bedrock"] as const;
export type Edition = (typeof editions)[number];
export type RangeRow = VersionRange & { exclude?: boolean };
export type EditionRows = { edition: Edition; claims: RangeRow[] };

export function editionRows(spec: VersionSpec): EditionRows[] {
  return editions.flatMap((edition) => {
    const entry = edition === "Java" ? spec.java : spec.bedrock;
    return entry
      ? [
          {
            edition,
            claims: [
              ...(entry.include ?? []),
              ...(entry.exclude ?? []).map((range) => ({ ...range, exclude: true })),
            ],
          },
        ]
      : [];
  });
}

export function claimLabel({ from, to, exclude }: RangeRow): string {
  const range =
    to == null
      ? m.buildReleasesOnward({ first: from })
      : to === from
        ? from
        : m.buildReleaseRange({ first: from, last: to });
  return exclude ? m.draftCompatibilityExcept({ range }) : range;
}

export const compatibilityEdition = (edition: Edition) =>
  edition === "Java" ? m.recordsEditionJava() : m.recordsEditionBedrock();

export function editionSummary({ edition, claims }: EditionRows): string {
  const name = compatibilityEdition(edition);
  return claims.length === 0
    ? name
    : m.buildEditionReleases({ edition: name, releases: formatList(claims.map(claimLabel)) });
}
