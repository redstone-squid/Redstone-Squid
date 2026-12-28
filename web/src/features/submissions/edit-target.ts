import type {
  BuildEditMode,
  BuildMedia,
  FormFieldResponse,
  SchematicSharingSummary,
} from "@/generated/types.gen";
import type { TestedRelease } from "./draft-validation";

/** The build an edit draft changes, and how its changes are reviewed. */
export type EditTarget = {
  name: string;
  /** The build's page, or its submission's while it is in review. */
  href: string;
  mode: BuildEditMode;
  /** The build is still in review, so saving changes it directly and restarts its vote. */
  pending?: boolean;
  /** The build cannot move to another category. */
  fixedCategory?: boolean;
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
