import type { SubmissionChange, SubmissionView } from "@/generated/types.gen";
import { changeRows, fieldLabel } from "./status";

/** The form asks for a size side by side; a review reads and compares it as one fact. */
const SIDES: Record<string, string> = {
  capture_width: "dimensions",
  capture_height: "dimensions",
  capture_depth: "dimensions",
  opening_width: "door_dimensions",
  opening_height: "door_dimensions",
  opening_depth: "door_dimensions",
};
const fact = (field: string) => SIDES[field] ?? field;

/** Whether a change is to the fact that form field `field` is part of. */
export function changesField(change: SubmissionChange, field: string): boolean {
  return [fact(field), `normal_${field}`].includes(change.field);
}

export const sameFact = (one: string, other: string) => fact(one) === fact(other);

type Labels = Pick<SubmissionView, "fields">;

/** What a field is called, in the build's own form where it has one. */
export function reviewFieldLabel(field: string, { fields }: Labels): string {
  const label = fields?.find(({ id }) => id === field)?.label;
  return fieldLabel(fact(field), label);
}

/** Changes as rows labelled like the build's form. */
export const reviewChanges = (changes: SubmissionChange[], labels: Labels) =>
  changeRows(changes, (field) => reviewFieldLabel(field, labels));

/** The facts a message can be about, one per size rather than one per side. */
export function messageTargets(labels: Labels): { value: string; label: string }[] {
  const seen = new Set<string>();
  return (labels.fields ?? []).flatMap(({ id }) => {
    if (seen.has(fact(id)) || /_(?:approximate|proposals)$|^new_|^details_verified$/.test(id))
      return [];
    seen.add(fact(id));
    return [{ value: id, label: reviewFieldLabel(id, labels) }];
  });
}

/**
 * The version whose differences from the latest matter most to this viewer: the one they voted
 * on, else the one staff last decided on, else the first. Null when there is only one.
 */
export function comparedVersion({ conversation }: Pick<SubmissionView, "conversation">) {
  const latest = conversation?.versions?.length ?? 0;
  if (latest < 2) return null;
  const decided = conversation?.entries.findLast(
    ({ event, version = 1 }) =>
      event !== null && event !== "edited" && event !== "resubmitted" && version < latest,
  );
  return conversation?.outdated_vote?.version ?? decided?.version ?? 1;
}
