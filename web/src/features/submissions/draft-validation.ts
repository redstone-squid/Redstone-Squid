import { uniqBy } from "es-toolkit";
import { formatList } from "@/locales/format";
import * as m from "@/locales/messages.gen";
import { readCompatibility } from "./compatibility";
import { readStrings, readTags, type DraftForm, type DraftField as Field } from "./draft-form";
import type { DraftSnapshot } from "./draft-sync";

export type TestedRelease = { edition: "Java" | "Bedrock"; label: string };

/** Check only the visible answers, including fields inside collapsed details. */
export function compatibilityConflicts(
  form: DraftForm,
  values: DraftSnapshot["values"],
  fields: Field[],
  testedReleases: TestedRelease[] = [],
) {
  const compatibility = form.field("version_spec");
  const selectedEditions = compatibility
    ? readCompatibility(form.value(compatibility, values)).map((entry) => entry.edition)
    : [];
  const reportConflicts = testedReleases.filter(
    (report) => selectedEditions.length > 0 && !selectedEditions.includes(report.edition),
  );
  const tags: string[] = [];
  const corrections: { field: Field; value: DraftSnapshot["values"][string] | null }[] = [];
  for (const field of fields) {
    if (selectedEditions.length === 0) break;
    const value = form.value(field, values);
    const selected =
      field.control === "showcase_tags"
        ? readTags(value).map((tag) => tag.key)
        : readStrings(value);
    if (selected.length === 0) continue;
    const conflicts = form
      .options(field)
      .filter(
        (option) =>
          option.edition != null &&
          !selectedEditions.includes(option.edition) &&
          selected.includes(option.value),
      );
    if (conflicts.length === 0) continue;
    tags.push(...conflicts.map((option) => option.label));
    const excluded = new Set(conflicts.map((option) => option.value));
    const next =
      field.control === "showcase_tags"
        ? readTags(value).filter((tag) => !excluded.has(tag.key))
        : selected.filter((key) => !excluded.has(key));
    corrections.push({ field, value: next.length > 0 ? next : null });
  }
  const compatibilityIssues: string[] = [];
  if (reportConflicts.length > 0)
    compatibilityIssues.push(
      m.draftCompatibilityReportConflict({
        releases: formatList(reportConflicts.map((report) => report.label)),
      }),
    );
  if (tags.length > 0)
    compatibilityIssues.push(m.draftCompatibilityTagConflict({ tags: formatList(tags) }));
  return { selectedEditions, compatibilityIssues, reportConflicts, corrections };
}

/** Whether the draft claims a Java release older than `release`, or null when it claims none. */
export function claimsBefore(
  form: DraftForm,
  values: DraftSnapshot["values"],
  release: string,
): boolean | null {
  const field = form.field("version_spec");
  if (!field) return null;
  const java = readCompatibility(form.value(field, values)).find(
    (entry) => entry.edition === "Java",
  );
  const claims = java?.claims.filter((claim) => !claim.exclude) ?? [];
  if (claims.length === 0) return null;
  // Rank 0 is the newest release.
  const ranks = new Map(
    form
      .options(field)
      .flatMap((option) =>
        option.release?.edition === "Java" ? [[option.release.number, option.release.rank]] : [],
      ),
  );
  const oldest = ranks.get(release);
  return oldest !== undefined && claims.some(({ from }) => (ranks.get(from) ?? 0) > oldest);
}

type ValidationInput = {
  form: DraftForm;
  /** The fields on screen; a missing answer to any other is not asked for. */
  fields: Field[];
  snapshot: DraftSnapshot;
  local: ReadonlyMap<string, string>;
  attempted: boolean;
  attemptIssues: DraftSnapshot["issues"];
  unresolved: string[];
  compatibilityIssues: string[];
};

/**
 * Build inline messages and the submission checklist from the same draft revision. `held` says
 * whether something the editor can check stops a submission. The issues of an earlier attempt
 * are listed but don't, since only another attempt tells whether they still stand.
 */
export function validateDraft({
  form,
  fields,
  snapshot,
  local,
  attempted,
  attemptIssues,
  unresolved,
  compatibilityIssues,
}: ValidationInput) {
  const { values } = snapshot;
  const compatibility = form.field("version_spec");
  const issues = uniqBy(
    [...snapshot.issues, ...attemptIssues],
    (issue) => `${issue.field_id}:${issue.reason}`,
  );
  const missing = (snapshot.progress?.missing ?? []).flatMap((id) => {
    const field = form.field(id);
    return field && fields.includes(field) ? [field] : [];
  });
  function fieldError(field: Field): string | undefined {
    const issue = issues.find((item) => item.field_id === field.id);
    if (issue) return form.issue(issue.reason, field);
    if (attempted && missing.includes(field)) return m.draftIssueRequired();
    const value = form.value(field, values);
    if (unresolved.includes(field.id) && (value == null || value === ""))
      return m.draftUnresolved();
    return undefined;
  }

  // One line per problem, in form order: values that won't save, missing answers, then the
  // server's issues. The same problem reported twice is listed once.
  const problems = [
    ...[...local].map(([id, message]) => ({
      fieldId: form.anchor(id),
      field: form.field(id),
      message,
      missing: false,
    })),
    ...compatibilityIssues.map((message) => ({
      fieldId: form.anchor("version_spec"),
      field: compatibility,
      message,
      missing: false,
    })),
    ...missing.map((field) => ({
      fieldId: form.anchor(field.id),
      field,
      message: m.draftIssueRequired(),
      missing: true,
    })),
  ];
  const blockers = uniqBy(
    [
      ...problems,
      ...issues.map((issue) => {
        const field = form.field(issue.field_id);
        return {
          fieldId: form.target(issue),
          field,
          message: form.issue(issue.reason, field),
          missing: false,
        };
      }),
    ],
    (blocker) => `${blocker.fieldId}:${blocker.message}`,
  ).map(({ fieldId, field, message, missing }) => ({
    fieldId,
    message: field ? m.draftIssueSummary({ field: field.label, message }) : message,
    // Before a submit attempt the panel lists a missing answer by its field alone.
    checklist: field && missing ? field.label : undefined,
  }));

  return { blockers, held: problems.length > 0, fieldError };
}
