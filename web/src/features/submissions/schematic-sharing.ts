import type { SubmissionSchematicLicense } from "@/generated/types.gen";

/** What an edit does to a schematic the build already has. */
export type SharingPlan = {
  action: "keep" | "withdraw" | "publish" | "remove";
  license: SubmissionSchematicLicense | null;
  attested: boolean;
};

export const KEEP: SharingPlan = { action: "keep", license: null, attested: false };
