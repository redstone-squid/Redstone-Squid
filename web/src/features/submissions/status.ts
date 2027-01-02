import { editionSummary } from "@/locales/releases";
import { readCompatibility } from "./compatibility";
import { durationText } from "@/locales/durations";
import { formatList } from "@/locales/format";
import { launchesText } from "@/locales/launches";
import * as m from "@/locales/messages.gen";
import { buildKindLabel, recordFactLabel, schematicLicenseLabel } from "@/locales/vocabulary.gen";
import type {
  BuildKind,
  EditFileSelection,
  SchematicRightsPolicy,
  SubmissionChange,
  VoteSessionDetail,
} from "@/generated/types.gen";

const FIELD_LABELS: Record<string, () => string> = {
  category: m.draftCategory,
  title: m.submissionFieldTitle,
  display_name: m.submissionFieldTitle,
  description: m.submissionFieldDescription,
  creators: m.buildCreators,
  dimensions: m.buildDimensions,
  door_dimensions: m.buildDoorSize,
  reported_volume: m.buildReportedVolume,
  normal_opening_time: m.buildOpening,
  normal_closing_time: m.buildClosing,
  opening_reset_time: m.buildOpeningReset,
  closing_reset_time: m.buildClosingReset,
  opening_time: m.buildOpening,
  closing_time: m.buildClosing,
  visible_opening_time: m.buildVisibleOpening,
  visible_closing_time: m.buildVisibleClosing,
  media: m.versionMedia,
  schematics: m.versionSchematics,
  draft_files: m.versionFiles,
  extension_time: m.buildExtension,
  retraction_time: m.buildRetraction,
  extension_reset_time: () => recordFactLabel("extension_reset"),
  retraction_reset_time: () => recordFactLabel("retraction_reset"),
  version_spec: m.draftVersions,
  versions: m.recordVersionScope,
  completion_date: () => recordFactLabel("completion_at"),
};

/** A submitted field's label, else what the form calls it; other fields read as words. */
export function fieldLabel(key: string, formLabel?: string): string {
  const known = FIELD_LABELS[key];
  if (known) return known();
  if (formLabel !== undefined) return formLabel;
  const words = key.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

function policyText({ visibility, license }: SchematicRightsPolicy): string {
  if (visibility === "public_view") return m.draftSchematicView();
  return visibility === "public_download" && license != null
    ? m.draftSchematicPublic({ license: schematicLicenseLabel(license) })
    : m.draftSchematicReviewers();
}

/** `DraftFileEdit` in `squid/core/submissions/domain/build_edit.py`. */
type FileEdit = { media: string[]; schematics: string[]; selection: EditFileSelection };

/** What an edit does to a build's files, a line each. */
function filesText({ media, schematics, selection }: FileEdit): string {
  const name = (id: number) => m.draftSchematicNumber({ id });
  const removedMedia = selection.remove_media?.length ?? 0;
  return [
    ...(media.length > 0 ? [m.reviewFilesMediaAdded({ count: media.length })] : []),
    ...(removedMedia > 0 ? [m.reviewFilesMediaRemoved({ count: removedMedia })] : []),
    ...(schematics.length > 0 && selection.schematic_policy
      ? [
          m.reviewFilesSchematicsAdded({
            count: schematics.length,
            sharing: policyText(selection.schematic_policy),
          }),
        ]
      : []),
    ...(selection.remove_schematics ?? []).map((id) =>
      m.reviewFilesSchematicRemoved({ name: name(id) }),
    ),
    ...(selection.sharing ?? []).map(({ schematic_id, policy }) =>
      m.reviewFilesSchematic({ name: name(schematic_id), change: policyText(policy) }),
    ),
    ...(selection.launches ?? []).map(({ schematic_id, launches }) =>
      m.reviewFilesSchematic({
        name: m.draftLaunchOf({ name: name(schematic_id) }),
        change: launchesText(launches) ?? m.reviewFilesNoLaunches(),
      }),
    ),
  ].join("\n");
}

function display(key: string, value: unknown): string | null {
  if (value == null) return null;
  if (key === "draft_files") return filesText(value as FileEdit);
  if (key === "version_spec") {
    const entries = readCompatibility(value);
    return entries.length > 0 ? entries.map(editionSummary).join("\n") : null;
  }
  if (typeof value === "boolean") return value ? m.commonYes() : m.commonNo();
  if (typeof value === "number" && key.endsWith("_time")) return durationText(value);
  if (typeof value === "number" && key === "reported_volume")
    return m.buildBlocks({ count: value });
  // Older submissions capitalise the kind.
  if (typeof value === "string" && key === "category")
    return buildKindLabel(value.toLowerCase() as BuildKind);
  if (typeof value === "string" || typeof value === "number") return String(value);
  // A build's dimensions are [width, height, depth] in edits and an object in submitted facts.
  if (key === "dimensions" && Array.isArray(value) && value.length === 3) {
    const side = (index: number) => {
      const length: unknown = value[index];
      return typeof length === "number" ? length : m.buildDimensionUnknown();
    };
    return m.buildSize({ width: side(0), height: side(1), depth: side(2) });
  }
  if (isRecord(value) && ["width", "height", "depth"].every((side) => side in value)) {
    const side = (name: string) => {
      const length = value[name];
      return typeof length === "number" ? length : m.buildDimensionUnknown();
    };
    return m.buildSize({ width: side("width"), height: side("height"), depth: side("depth") });
  }
  if (Array.isArray(value)) {
    const items = value.flatMap((item): string[] => {
      if (isRecord(item) && typeof item.url === "string") return [item.url];
      if (isRecord(item) && typeof item.name === "string") return [item.name];
      return typeof item === "object" || item == null ? [] : [String(item)];
    });
    return items.length > 0 ? formatList(items) : null;
  }
  return null;
}

/**
 * Submitted facts as labelled rows: sizes read "9 × 7 × 4", timings carry their unit, credit
 * lists read as names, and nested groups prefix their fields with the group's label. Empty
 * values are left out; zero and false stay.
 */
export function factRows(
  facts: Record<string, unknown>,
  parent = "",
): { key: string; term: string; value: string }[] {
  return Object.entries(facts).flatMap(([key, value]) => {
    if (key.endsWith("_approximate") && facts[key.slice(0, -"_approximate".length)] != null)
      return [];
    const term = parent === "" ? fieldLabel(key) : `${parent} · ${fieldLabel(key)}`;
    const shown = display(key, value);
    if (shown !== null)
      return [
        {
          key: parent === "" ? key : `${parent}.${key}`,
          term,
          value:
            facts[`${key}_approximate`] === true
              ? m.buildApproximateMeasurement({ value: shown })
              : shown,
        },
      ];
    return isRecord(value) ? factRows(value, term) : [];
  });
}

export function changeRows(
  changes: SubmissionChange[],
  label: (field: string) => string = (field) => fieldLabel(field),
) {
  function shown(key: string, value: unknown): string | null {
    const text = display(key, value);
    if (text !== null) return text;
    if (Array.isArray(value)) {
      const items = value.map((item) => shown(key, item)).filter(Boolean);
      return items.length > 0 ? items.join(", ") : null;
    }
    if (isRecord(value)) {
      const rows = factRows(value);
      return rows.length > 0
        ? rows.map(({ term, value }) => `${term} · ${value}`).join("\n")
        : null;
    }
    return null;
  }
  return changes.map(({ field, before, after }) => {
    const was = shown(field, before);
    const now = shown(field, after);
    return {
      label: label(field),
      before: was,
      after: now,
      kind:
        was === null && now !== null
          ? ("added" as const)
          : was !== null && now === null
            ? ("removed" as const)
            : ("changed" as const),
    };
  });
}

/** The credits an edit would link to an account once approved. */
export function nominatedCredits(changes: SubmissionChange[]) {
  const after = changes.find(({ field }) => field === "credits")?.after;
  return (Array.isArray(after) ? after : []).flatMap((credit: unknown) =>
    isRecord(credit) &&
    typeof credit.name === "string" &&
    typeof credit.proposed_creator_id === "string"
      ? [{ name: credit.name, accountId: credit.proposed_creator_id }]
      : [],
  );
}

/** Whether the viewer sees a submission's vote, and whether they are banned from it. */
export function votePart(vote: VoteSessionDetail | null) {
  const banned = vote?.viewer?.refusal === "banned";
  return {
    shown:
      vote?.tallies != null ||
      vote?.viewer?.eligible === true ||
      vote?.awaits_staff === true ||
      banned,
    banned,
  };
}

/** Why a decision or message on a submission was refused, with what was entered. */
export type SubmissionFailure = {
  decision?: {
    message: string;
    decision: string;
    reasons: string[];
    text: string;
  };
  conversation?: {
    message: string;
    kind: "note" | "message";
    signed: boolean;
    text: string;
    field: string;
  };
};
