import { omit } from "es-toolkit";
import type {
  DoorParameterization,
  ExpansionBranch,
  ExpansionParameter,
  ExpansionTiming,
} from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import type { FieldValue } from "./draft-form";

export const OPENING_AXES = ["width", "height", "depth"] as const;
export type OpeningAxis = (typeof OPENING_AXES)[number];
export type Opening = [number | null, number | null, number | null];
type PendingAxis = { size: number | null } | Omit<AdjustableAxis, "kind">;
export type OpeningEdit = DoorParameterization & {
  axis_edits?: Partial<Record<OpeningAxis, PendingAxis>>;
  measured?: Opening;
};

export type FixedAxis = { kind: "fixed"; size: number | null };
export type AdjustableAxis = {
  kind: "adjustable";
  parameter: string;
  /** Null when the source doesn't say. */
  minimum: number | null;
  maximum_kind: "unknown" | "finite" | "unbounded";
  maximum: number | null;
  /** Null when the source doesn't say. */
  step: number | null;
};
/** An expression, or a parameter with uneven steps. */
type FormulaAxis = { kind: "formula"; expression: string };
/** Variants disagree, so each variant states its own formula. */
type VariedAxis = { kind: "varied" };
export type AxisSize = FixedAxis | AdjustableAxis | FormulaAxis | VariedAxis;

const AXIS_PARAMETERS: Record<OpeningAxis, string> = { width: "w", height: "h", depth: "d" };
export const PARAMETER_NAME = /^[A-Z_]\w*$/i;

const record = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/** The saved answer as a document, or null when the door is built at one size. */
export function readExpansion(value: FieldValue): OpeningEdit | null {
  return record(value) ? value : null;
}

export const branchesOf = (expansion: DoorParameterization | null): ExpansionBranch[] =>
  expansion?.branches ?? [];
export const parametersOf = (expansion: DoorParameterization | null): ExpansionParameter[] =>
  expansion?.parameters ?? [];
/** Timings the server could not parse arrive as plain objects; only typed ones are editable. */
export const timingsOf = (branch: ExpansionBranch): ExpansionTiming[] =>
  (branch.timings ?? []).filter(
    (timing): timing is ExpansionTiming => record(timing) && typeof timing.expression === "string",
  );

/** How `expansion` sizes one axis. A document that leaves it unstated fixes it at an unknown size. */
export function readAxis(expansion: OpeningEdit | null, axis: OpeningAxis): AxisSize {
  const pending = expansion?.axis_edits?.[axis];
  if (pending)
    return "size" in pending ? { kind: "fixed", ...pending } : { kind: "adjustable", ...pending };
  const formulas = new Set(
    branchesOf(expansion).map((branch) => branch[`opening_${axis}`] ?? null),
  );
  if (formulas.size > 1) return { kind: "varied" };
  const formula = [...formulas][0] ?? null;
  if (formula === null) return { kind: "fixed", size: null };
  const text = formula.trim();
  if (/^\d+$/.test(text) && Number(text) > 0) return { kind: "fixed", size: Number(text) };
  const parameter = parametersOf(expansion).find((item) => item.name === text);
  if (!parameter || !evenSteps(parameter) || parameter.minimum === 0)
    return { kind: "formula", expression: formula };
  return {
    kind: "adjustable",
    parameter: parameter.name,
    minimum: parameter.minimum ?? null,
    maximum_kind: parameter.maximum_kind ?? "unknown",
    maximum: parameter.maximum ?? null,
    step: parameter.repeating_steps?.[0] ?? null,
  };
}

/** A new adjustable size for `axis`, starting at the measured size. */
export function startRange(axis: OpeningAxis, measured: number | null): AdjustableAxis {
  return {
    kind: "adjustable",
    parameter: AXIS_PARAMETERS[axis],
    minimum: measured,
    maximum_kind: "unbounded",
    maximum: null,
    step: 1,
  };
}

/** Why `size` can't be saved, or null. Matches the server's `AdjustableAxis` checks. */
export function rangeProblem(size: AdjustableAxis): "maximum" | "unreachable" | null {
  const { minimum, maximum, step } = size;
  if (minimum === null || maximum === null) return null;
  if (maximum < minimum) return "maximum";
  if (step !== null && (maximum - minimum) % step !== 0) return "unreachable";
  return null;
}

/** Keep the source intact until core applies all pending axes to this draft revision. */
export function withAxis(
  expansion: OpeningEdit | null,
  axis: OpeningAxis,
  size: FixedAxis | AdjustableAxis,
  measured: Opening = [null, null, null],
): OpeningEdit {
  const choice = omit(size, ["kind"]);
  return { ...expansion, measured, axis_edits: { ...expansion?.axis_edits, [axis]: choice } };
}

/** A free parameter name such as `n2`, for a parameter the user adds. */
export function freeName(name: string, taken: Set<string>): string {
  for (let n = 2; ; n++) if (!taken.has(`${name}${n}`)) return `${name}${n}`;
}

function evenSteps(parameter: ExpansionParameter): boolean {
  const initial = parameter.initial_steps ?? [];
  if (parameter.repeating_steps == null) return initial.length === 0;
  return initial.length === 0 && parameter.repeating_steps.length === 1;
}

const AXIS_LABELS = {
  width: m.draftExpansionWidth,
  height: m.draftExpansionHeight,
  depth: m.draftExpansionDepth,
} satisfies Record<OpeningAxis, () => string>;

/** The sizes on one line, such as "Width 3 and up · Height 4", for the changes an edit makes. */
export function expansionSummary(expansion: DoorParameterization): string {
  const parts = OPENING_AXES.flatMap((axis) => {
    const size = readAxis(expansion, axis);
    if (size.kind === "fixed" && size.size === null) return [];
    return [m.draftExpansionAxisSummary({ axis: AXIS_LABELS[axis](), size: axisText(size) })];
  });
  const count = branchesOf(expansion).length;
  if (count > 1) parts.push(m.draftExpansionVariantCount({ count }));
  return parts.length > 0 ? parts.join(" · ") : m.draftExpansionSourceOnly();
}

function axisText(size: AxisSize): string {
  switch (size.kind) {
    case "fixed": {
      return String(size.size);
    }
    case "formula": {
      return size.expression;
    }
    case "varied": {
      return m.draftExpansionVariesShort();
    }
    case "adjustable": {
      const start = size.minimum ?? "?";
      const range =
        size.maximum_kind === "finite"
          ? m.draftExpansionRangeFinite({ start, maximum: size.maximum ?? "?" })
          : size.maximum_kind === "unbounded"
            ? m.draftExpansionRangeUnbounded({ start })
            : m.draftExpansionRangeUnknown({ start });
      return size.step != null && size.step > 1
        ? m.draftExpansionRangeStep({ range, step: size.step })
        : range;
    }
  }
}
