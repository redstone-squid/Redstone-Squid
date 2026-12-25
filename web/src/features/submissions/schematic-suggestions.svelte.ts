import { isEqual } from "es-toolkit";
import { SvelteMap } from "svelte/reactivity";
import type { SchematicFieldSuggestion } from "@/generated/types.gen";
import type { DraftAnswers } from "./draft-answers.svelte";
import { readStrings, type DraftField, type FieldValue } from "./draft-form";

/** Answers read from the draft's schematic: offered to the author, or filled in when empty. */
export class SchematicSuggestions {
  /** Answers filled in during this visit, by field ID, until they are undone. */
  readonly #filled = new SvelteMap<string, FieldValue>();
  readonly #answers: DraftAnswers;
  readonly #visible: (field: DraftField) => boolean;

  constructor(answers: DraftAnswers, visible: (field: DraftField) => boolean) {
    this.#answers = answers;
    this.#visible = visible;
  }

  /**
   * A suggestion as text, or null when it has nothing to offer: the field is hidden, already
   * has the answer, or lists choices of its own. `review` describes those last two anyway.
   */
  describe(suggestion: SchematicFieldSuggestion, review = false) {
    const { form } = this.#answers;
    const field = form.field(suggestion.field_id);
    if (!field || !this.#visible(field)) return null;
    const current = this.#answers.value(field);
    if (
      !review &&
      (isEqual(current, suggestion.value) ||
        (field.control === "multi_choice" && readStrings(current).length > 0))
    )
      return null;
    const value = form.display(field, suggestion.value);
    return value === null ? null : { label: field.label, value };
  }

  apply(suggestions: SchematicFieldSuggestion[]): void {
    for (const { field_id, value } of suggestions) {
      const field = this.#answers.form.field(field_id);
      if (field) this.#answers.edit(field, value, "now");
    }
  }

  /** Fill in the empty answers the schematic measures. */
  fill(suggestions: SchematicFieldSuggestion[]): void {
    const { form, values } = this.#answers;
    for (const { field_id, value } of suggestions) {
      const field = form.field(field_id);
      if (!field || !this.#visible(field) || form.display(field, values[field_id]) !== null)
        continue;
      this.#filled.set(field_id, value);
      this.#answers.edit(field, value, "now");
    }
  }

  /** Whether the field still has the answer `fill` gave it. */
  filled(field: DraftField): boolean {
    return (
      this.#filled.has(field.id) && isEqual(this.#filled.get(field.id), this.#answers.value(field))
    );
  }

  /** Clear the filled answers among `fields` that haven't changed since. */
  undo(fields: DraftField[]): void {
    for (const field of fields) if (this.filled(field)) this.#answers.edit(field, null, "now");
    this.#filled.clear();
  }
}
