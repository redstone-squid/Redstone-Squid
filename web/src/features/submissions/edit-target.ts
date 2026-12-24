import type {
  BuildEditMode,
  BuildMedia,
  FormFieldResponse,
  SchematicSharingSummary,
} from "@/generated/types.gen";
import type { TestedRelease } from "./draft-validation";

/** The published build an edit draft changes, and how its changes are reviewed. */
export type EditTarget = {
  name: string;
  href: string;
  mode: BuildEditMode;
  /** The labels of the build's category and the draft's, when the draft moves the build. */
  category?: { before: string; after: string };
  media?: BuildMedia[];
  schematics?: SchematicSharingSummary[];
  sharing?: FormFieldResponse[];
  testedReleases?: TestedRelease[];
  /** The changes staff asked for while they stand, worded for the author. */
  requested?: RequestedChanges;
};

export type RequestedChanges = {
  /** Each reason with what to do about it. */
  reasons: string[];
  message: string | null;
  /** The reasons pointing at each field, by field ID. */
  fields: Record<string, string>;
};
