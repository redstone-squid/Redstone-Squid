import type { EditionSpec, VersionRange } from "@/generated/types.gen";
import { editionRows, type EditionRows } from "@/locales/releases";

function isRange(value: unknown): value is VersionRange {
  return (
    typeof value === "object" &&
    value !== null &&
    "from" in value &&
    typeof value.from === "string" &&
    (!("to" in value) || value.to == null || typeof value.to === "string")
  );
}

function isEdition(value: unknown): value is EditionSpec {
  return (
    typeof value === "object" &&
    value !== null &&
    (!("include" in value) || (Array.isArray(value.include) && value.include.every(isRange))) &&
    (!("exclude" in value) || (Array.isArray(value.exclude) && value.exclude.every(isRange)))
  );
}

export function readCompatibility(value: unknown): EditionRows[] {
  if (typeof value !== "object" || value === null) return [];
  return editionRows({
    java: "java" in value && isEdition(value.java) ? value.java : null,
    bedrock: "bedrock" in value && isEdition(value.bedrock) ? value.bedrock : null,
  });
}
