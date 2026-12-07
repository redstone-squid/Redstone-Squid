import { cn } from "@/ui/cn";

// Styles shared by the form controls in this folder. Only src/ui imports them.

export const labelClass = cn("font-semibold text-fg");

const controlBorder = cn(
  "rounded-sm border border-line-strong bg-surface text-fg",
  "transition-[border-color] duration-fast ease-standard",
);
/** A native input, select or textarea. Callers add the inline padding and `min-h-control`. */
export const inputClass = cn(
  controlBorder,
  "min-w-0 py-2 placeholder:text-fg-muted",
  "hover:not-disabled:not-readonly:not-aria-invalid:border-fg-muted aria-invalid:border-danger",
  "disabled:cursor-not-allowed disabled:bg-surface-muted disabled:text-fg-muted",
  "readonly:bg-surface-muted",
);
/**
 * A box around a borderless input and its adornments (prefix, unit, clear button). The box
 * draws the border, hover, invalid and focus states of the input inside it.
 */
export const boxClass = cn(
  controlBorder,
  "flex min-h-control w-full min-w-0",
  "hover:not-data-disabled:not-has-aria-invalid:border-fg-muted has-aria-invalid:border-danger",
  "has-focus-visible:outline-3 has-focus-visible:outline-offset-3 has-focus-visible:outline-focus",
  "data-disabled:bg-surface-muted data-disabled:text-fg-muted data-readonly:bg-surface-muted",
);
/** An icon button inside `boxClass`, such as clear. Callers add the width. */
export const boxButtonClass = cn(
  "grid shrink-0 cursor-pointer place-items-center text-fg-muted hover:text-fg focus-visible:-outline-offset-3",
  "disabled:cursor-not-allowed disabled:hover:text-fg-muted",
);
/** The input inside `boxClass`. Callers add the padding, which depends on what shares the box. */
export const boxInputClass = cn(
  "min-w-0 flex-1 bg-transparent placeholder:text-fg-muted focus-visible:outline-none",
  "disabled:cursor-not-allowed",
);
/** A native checkbox or radio, aligned with the first line of its label. */
export const checkboxClass = cn(
  "mt-0.5 size-4.5 shrink-0 cursor-pointer accent-accent disabled:cursor-not-allowed",
);

/** The typed parts of a date or time inside `boxClass`, and each part. */
export const segmentGroupClass = cn(
  "flex min-w-0 flex-1 flex-wrap items-center px-3 py-2 tabular-nums",
);
export const segmentClass = cn(
  "rounded-xs px-0.5 caret-transparent focus-visible:forced-highlight focus-visible:bg-accent-soft focus-visible:outline-none",
  "data-empty:text-fg-muted data-[segment=literal]:px-0 data-[segment=literal]:text-fg-muted",
);
/** The month and year selects and the page buttons in a calendar's header. */
export const calendarSelectClass = cn(
  "min-h-control-sm cursor-pointer rounded-sm border border-line-strong bg-surface px-1 text-sm",
  "font-semibold text-fg hover:border-fg-muted",
);
export const calendarPageClass = cn(
  boxButtonClass,
  "size-control-sm rounded-sm hover:bg-surface-muted",
);
/** A day in a calendar grid. Callers add how a selected day looks. */
export const calendarDayClass = cn(
  "grid size-control-sm cursor-pointer place-items-center rounded-sm text-sm text-fg tabular-nums",
  "hover:bg-surface-muted data-outside-month:text-fg-muted data-today:font-bold data-today:underline",
  "data-disabled:cursor-not-allowed data-disabled:text-fg-muted data-disabled:not-data-outside-month:line-through data-disabled:hover:bg-transparent",
  "data-unavailable:cursor-not-allowed data-unavailable:text-fg-muted data-unavailable:line-through",
  "focus-visible:outline-offset-1",
);
/** Hint and error text under a control. */
export const fieldMessageClass = cn("text-xs text-fg-muted");
export const fieldErrorClass = cn("flex items-start gap-1.5 text-xs font-medium text-danger");

/** One option in the floating list under a combobox or autocomplete. */
export const popupOptionClass = cn(
  "grid cursor-pointer gap-0.5 rounded-xs px-3 py-2 text-sm wrap-anywhere text-fg",
  "hover:bg-surface-muted aria-selected:forced-highlight aria-selected:bg-accent-soft data-highlighted:forced-highlight data-highlighted:bg-accent-soft",
);
