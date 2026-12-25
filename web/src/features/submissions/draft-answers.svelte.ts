import { SvelteMap } from "svelte/reactivity";
import { type DraftField, type DraftForm, type FieldValue } from "./draft-form";
import type { DraftSnapshot, DraftSync } from "./draft-sync";
import type { Edition } from "./compatibility";

type Options = {
  form: DraftForm;
  sync: DraftSync;
  snapshot: () => DraftSnapshot;
  /** The editions the build works in, which narrow the choices of other fields. */
  editions: () => Edition[];
  /** What the server or the submit check says is wrong with a field. */
  error: (field: DraftField) => string | undefined;
  /** Called before a field's answer changes. */
  onEdit: (field: DraftField) => void;
};

/** A draft's answers as its fields read and change them. */
export class DraftAnswers {
  /** Whether an answer changed during this visit. */
  touched = $state(false);
  /** Parse and bound errors that keep a typed value out of the draft, by field ID. */
  readonly unsaved = new SvelteMap<string, string>();
  readonly form: DraftForm;
  readonly #options: Options;

  constructor(options: Options) {
    this.form = options.form;
    this.#options = options;
  }

  get values(): DraftSnapshot["values"] {
    return this.#options.snapshot().values;
  }

  value(field: DraftField): FieldValue {
    return this.form.value(field, this.values);
  }

  /** The field's choices that suit the editions the build works in. */
  available(field: DraftField) {
    return this.form.available(field, this.value(field), this.#options.editions());
  }

  error(field: DraftField): string | undefined {
    return this.#options.error(field);
  }

  /** Save an answer; null or an empty list clears it. */
  edit(field: DraftField, value: FieldValue, when: "idle" | "now"): void {
    const { sync, onEdit } = this.#options;
    const cleared = value == null || (Array.isArray(value) && value.length === 0);
    this.touched = true;
    onEdit(field);
    if (cleared && field.approximate_field != null && this.values[field.approximate_field] === true)
      sync.edit({ field_id: field.approximate_field, kind: "unset" }, "idle");
    sync.edit(
      cleared ? { field_id: field.id, kind: "unset" } : { field_id: field.id, kind: "set", value },
      when,
    );
  }

  /** Report why a typed value isn't saved, or null once it is. */
  reject(field: DraftField, message: string | null): void {
    if (message === null) {
      this.unsaved.delete(field.id);
      return;
    }
    this.unsaved.set(field.id, message);
    // A door's sizes are several inputs; those that are valid still save.
    if (field.control !== "door_expansion") this.#options.sync.revert(field.id);
  }
}
