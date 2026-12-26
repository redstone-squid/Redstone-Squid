import type { LucideIcon } from "@lucide/svelte";

/** An input method owns these keys, including Enter while accepting a candidate. */
export function isComposing(event: KeyboardEvent): boolean {
  // Safari can send compositionend just before the confirming Enter, leaving only VK_PROCESSKEY.
  // eslint-disable-next-line @typescript-eslint/no-deprecated, unicorn/prefer-keyboard-event-key
  return event.isComposing || (event.key === "Enter" && event.keyCode === 229);
}

/** The text and layout every field accepts. Optional fields pass `detail: "optional"`. */
export type FieldMessages = {
  label: string;
  detail?: string;
  requiredLabel?: string;
  hint?: string | null;
  error?: string | null;
  /**
   * Background the reader may want but doesn't need to fill the field, behind an (i) after the
   * label. `label` names that button, such as "About the creator filter": give it a message
   * of its own, because a template around the field's label can't be translated well. Put
   * anything the reader needs to act in `hint`.
   */
  help?: FieldHelp;
  /**
   * `beside` puts a single control's label on its line, for a field among filters or in a
   * toolbar; a group keeps its label above. Hide the label only where a visible heading names
   * the field, such as a table cell.
   */
  labelVisibility?: "visible" | "beside" | "hidden";
  /** Size the control to its expected value: `md`, `sm` and `xs` fit 30, 16 and 8 characters. */
  width?: "full" | "md" | "sm" | "xs";
};

export type FieldHelp = { text: string; label: string };

type FieldAccessibility = Pick<FieldMessages, "hint" | "error"> & {
  "aria-describedby"?: string | null;
  "aria-invalid"?: boolean | "true" | "false" | "grammar" | "spelling" | null;
};

/** The id, description and invalid state of a control, matching what `FieldFrame` renders. */
export function fieldAttributes(
  id: string,
  { hint, error, "aria-describedby": describedBy, "aria-invalid": invalid }: FieldAccessibility,
) {
  const descriptions = [
    describedBy,
    hint == null || hint === "" ? undefined : `${id}-hint`,
    error == null || error === "" ? undefined : `${id}-error`,
  ].filter(Boolean);
  return {
    id,
    "aria-describedby": descriptions.length > 0 ? descriptions.join(" ") : undefined,
    "aria-invalid": invalid ?? Boolean(error),
  };
}

export type SelectOption = { value: string; label: string; disabled?: boolean };
export type ComboboxOption = SelectOption & { description?: string; group?: string };
/** `group` lists the option under that heading in a `ChoiceGroup`. */
export type ChoiceOption = ComboboxOption & { icon?: LucideIcon; help?: FieldHelp };

type Suggestion = { value: string; label: string; description?: string | null };
export type Suggestions = {
  items: Suggestion[];
  /** The span of the value that a chosen suggestion replaces; the whole value when absent. */
  replacement?: { start: number; end: number } | null;
};
/** What `Autocomplete` needs to suggest values: the loader and its status text. */
export type SuggestionSource = {
  load: (value: string, cursor: number | null, signal: AbortSignal) => Promise<Suggestions>;
  labels: {
    suggestions: string;
    loading: string;
    error: string;
    noResults: string;
    count: (count: number) => string;
  };
};
