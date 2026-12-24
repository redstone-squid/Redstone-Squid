import { durationText } from "@/locales/durations";
import { formatList } from "@/locales/format";
import * as m from "@/locales/messages.gen";
import { recordFactLabel } from "@/locales/vocabulary.gen";
import type { SubmissionChange } from "@/generated/types.gen";

const STATUSES = {
  approved: { label: m.creatorClaimApproved, tone: "success" },
  rejected: { label: m.creatorClaimRejected, tone: "danger" },
  cancelled: { label: m.submissionCancelled, tone: "info" },
  stale: { label: m.submissionReviewStale, tone: "warning" },
  pending: { label: m.creatorClaimPending, tone: "info" },
  changes_requested: { label: m.submissionChangesRequested, tone: "warning" },
} as const;

const status = (value: string) =>
  Object.hasOwn(STATUSES, value) ? STATUSES[value as keyof typeof STATUSES] : STATUSES.pending;

export const statusLabel = (value: string): string => status(value).label();

/** The `Notice` tone for a submission status. */
export const statusTone = (value: string) => status(value).tone;

const FIELD_LABELS: Record<string, () => string> = {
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
  extension_time: m.buildExtension,
  retraction_time: m.buildRetraction,
  extension_reset_time: () => recordFactLabel("extension_reset"),
  retraction_reset_time: () => recordFactLabel("retraction_reset"),
  versions: m.recordVersionScope,
  completion_date: () => recordFactLabel("completion_at"),
};

/** A submitted field's label; fields this site does not know read as words. */
function fieldLabel(key: string): string {
  const known = FIELD_LABELS[key];
  if (known) return known();
  const words = key.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

function display(key: string, value: unknown): string | null {
  if (value == null) return null;
  if (typeof value === "boolean") return value ? m.commonYes() : m.commonNo();
  if (typeof value === "number" && key.endsWith("_time")) return durationText(value);
  if (typeof value === "number" && key === "reported_volume")
    return m.buildBlocks({ count: value });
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

/**
 * An edit's changes as `Diff` rows, labelled and formatted like submitted facts. A value this
 * site cannot format reads as JSON rather than as missing.
 */
export function changeRows(changes: SubmissionChange[]) {
  const shown = (key: string, value: unknown) =>
    display(key, value) ??
    (value == null || (Array.isArray(value) && value.length === 0) ? null : JSON.stringify(value));
  return changes.map(({ field, before, after }) => {
    const was = shown(field, before);
    const now = shown(field, after);
    return {
      label: fieldLabel(field),
      before: was,
      after: now,
      kind:
        was === null
          ? ("added" as const)
          : now === null
            ? ("removed" as const)
            : ("changed" as const),
    };
  });
}

/** Why a decision or a message on the submission page was refused, with what was entered. */
export type SubmissionFailure = {
  decision?: {
    message: string;
    decision: string;
    reasons: string[];
    /** The fields chosen for each reason, by reason code. */
    fields: Record<string, string[]>;
    text: string;
  };
  conversation?: { message: string; kind: "note" | "message"; text: string; signed: boolean };
};
