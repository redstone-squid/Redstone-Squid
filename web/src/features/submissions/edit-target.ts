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
  media?: BuildMedia[];
  schematics?: SchematicSharingSummary[];
  sharing?: FormFieldResponse[];
  testedReleases?: TestedRelease[];
};
