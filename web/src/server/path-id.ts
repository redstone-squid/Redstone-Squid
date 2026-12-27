import { ApiError } from "@/api-client/api-error";
import { parseInteger } from "@/navigation/query";

/** Numeric resource IDs are positive decimal integers. Record URLs may append a title. */
export function pathId(segment: string | undefined, options?: { slug?: boolean }): number {
  const id = parseInteger(options?.slug ? segment?.split("-", 1)[0] : segment);
  if (id === undefined || id < 1) throw new ApiError(404);
  return id;
}
