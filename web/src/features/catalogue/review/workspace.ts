import type {
  CatalogueIssue,
  ReviewPatch,
  ReviewTopic,
  TimingConvention,
} from "@/generated/types.gen";
import * as m from "@/locales/messages-workspace.gen";

export const topics: Record<ReviewTopic, () => string> = {
  attachments: m.workspaceAttachments,
  size: m.workspaceSize,
  timings: m.workspaceTimings,
  variants: m.workspaceVariants,
  type: m.workspaceType,
  restrictions: m.workspaceRestrictions,
  credits: m.workspaceCredits,
  other: m.workspaceOther,
};

export type Selection = {
  files: Record<string, string>;
  notes: number[];
  measure: boolean;
  time: boolean;
  width: string;
  height: string;
  depth: string;
  reported: string;
  opening: string;
  closing: string;
  convention: TimingConvention | "";
};

export function initialSelection(issue: CatalogueIssue): Selection {
  return {
    files: {},
    notes: [],
    measure: false,
    time: false,
    width: String(issue.width ?? ""),
    height: String(issue.height ?? ""),
    depth: String(issue.depth ?? ""),
    reported: String(issue.reported ?? ""),
    opening: String(issue.timings.opening_time ?? ""),
    closing: String(issue.timings.closing_time ?? ""),
    convention: issue.convention ?? "",
  };
}

export function selectionPatch(issue: CatalogueIssue, draft: Selection): ReviewPatch | null {
  const assign: string[] = [];
  const exclude: Record<string, string> = {};
  for (const [file, value] of Object.entries(draft.files)) {
    if (value === "assign") assign.push(file);
    else if (value !== "") exclude[file] = value;
  }
  if (
    assign.length === 0 &&
    Object.keys(exclude).length === 0 &&
    draft.notes.length === 0 &&
    !draft.measure &&
    !draft.time
  )
    return null;
  const number = (raw: string, min: number, max = 1_000_000) => {
    const value = Number(raw);
    if (!/^\d+$/.test(raw) || !Number.isSafeInteger(value) || value < min || value > max)
      throw new RangeError(m.workspaceInvalid());
    return value;
  };
  return {
    build_id: issue.id,
    revision: issue.revision,
    assign,
    exclude,
    resolve: draft.notes,
    size: draft.measure
      ? {
          width: number(draft.width, 1),
          height: number(draft.height, 1),
          depth: number(draft.depth, 1),
          reported:
            draft.reported !== "" ? number(draft.reported, 1, Number.MAX_SAFE_INTEGER) : null,
        }
      : null,
    timing: draft.time
      ? {
          opening: draft.opening !== "" ? number(draft.opening, 0) : null,
          closing: draft.closing !== "" ? number(draft.closing, 0) : null,
          convention: draft.convention === "" ? null : draft.convention,
        }
      : null,
  };
}
