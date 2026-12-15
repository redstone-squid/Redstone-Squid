import * as m from "@/locales/messages.gen";
import type {
  EditFileSelection,
  SchematicRightsPolicy,
  SchematicSharingChange,
  SchematicSharingSummary,
  SubmissionSchematicLicense,
} from "@/generated/types.gen";

/** What an edit does to a schematic the build already has. */
export type SharingPlan = {
  action: "keep" | "withdraw" | "publish" | "remove";
  license: SubmissionSchematicLicense | null;
  attested: boolean;
};

export const KEEP: SharingPlan = { action: "keep", license: null, attested: false };

export type PlannedChange = { item: SchematicSharingSummary; plan: SharingPlan };

type EditFiles = {
  removedMedia: string[];
  planned: PlannedChange[];
  publish: boolean;
  license: SubmissionSchematicLicense | null;
  attested: boolean;
  licenseLabel?: string;
  rightsLabel?: string;
};

/** Validate publication rights before including any file changes in the edit. */
export function editFileSelection({
  removedMedia,
  planned,
  publish,
  license,
  attested,
  licenseLabel,
  rightsLabel,
}: EditFiles): EditFileSelection | string {
  const remove: number[] = [];
  const sharing: SchematicSharingChange[] = [];
  const privatePolicy: SchematicRightsPolicy = {
    visibility: "reviewer_only",
    license: null,
    rights_attested: false,
  };
  for (const { item, plan } of planned) {
    switch (plan.action) {
      case "remove": {
        remove.push(item.id);
        break;
      }
      case "withdraw": {
        sharing.push({ schematic_id: item.id, policy: privatePolicy });
        break;
      }
      case "publish": {
        if (plan.license == null || !plan.attested)
          return m.draftIssueSummary({
            field: m.draftSchematicNumber({ id: item.id }),
            message:
              plan.license == null ? m.draftSchematicLicenseMissing() : m.draftIssueRequired(),
          });
        sharing.push({
          schematic_id: item.id,
          policy: { visibility: "public_download", license: plan.license, rights_attested: true },
        });
        break;
      }
      case "keep": {
        break;
      }
    }
  }
  if (publish && (license == null || !attested))
    return m.draftIssueSummary({
      field: (license == null ? licenseLabel : rightsLabel) ?? m.draftSchematic(),
      message: m.draftIssueRequired(),
    });
  return {
    remove_media: removedMedia,
    remove_schematics: remove,
    sharing,
    schematic_policy: publish
      ? { visibility: "public_download", license, rights_attested: true }
      : privatePolicy,
  };
}
