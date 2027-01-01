import { partition } from "es-toolkit";
import { SvelteSet } from "svelte/reactivity";
import type { BrowserApi } from "@/api-client/mutation";
import type {
  DraftMediaListResponse,
  DraftSchematicResponse,
  FormManifestResponse,
  OldestRelease,
  StoredDraftResponse,
} from "@/generated/types.gen";
import * as m from "@/locales/messages.gen";
import { DraftActions, type AttachmentSelection } from "./draft-actions.svelte";
import { DraftAnswers } from "./draft-answers.svelte";
import {
  DraftForm,
  SCHEMATIC_RIGHTS,
  WEB_CAPABILITIES,
  readStrings,
  type DraftField,
  type OptionSets,
} from "./draft-form";
import { DraftSync, draftTransport, type DraftSnapshot } from "./draft-sync";
import { claimsBefore, compatibilityConflicts, validateDraft } from "./draft-validation";
import { EditChanges } from "./edit-changes.svelte";
import type { EditTarget } from "./edit-target";
import type { FinalizationOutcome } from "./finalization";
import { OPENING_AXES, readAxis, readExpansion, type Opening } from "./expansion";
import { publicLookups } from "./public-lookups";
import { SchematicSuggestions } from "./schematic-suggestions.svelte";

export type DraftFiles = { schematics: DraftSchematicResponse[]; media: DraftMediaListResponse };

type Options = {
  api: BrowserApi;
  baseUrl: string;
  draft: StoredDraftResponse;
  /** The draft exists only in this page until something saves it. */
  unsaved: boolean;
  manifest: FormManifestResponse;
  options: OptionSets;
  edit?: EditTarget;
  files?: DraftFiles;
  /** Keep answers in this tab, under this name, until the draft is submitted; see `DraftSync`. */
  hold?: string;
  onSaved?: (draft: StoredDraftResponse) => void;
  /** Called when a submission ends without leaving the page. */
  onStopped?: () => void;
  /** Takes over from opening the submission or build a finished draft led to. */
  onFinished?: (outcome: FinalizationOutcome) => void;
  /** Takes over from opening the user's builds once the draft is deleted. */
  onDiscarded?: () => void;
};

/**
 * A draft while a page edits it: its form and answers, what is wrong with them, and saving and
 * submitting them. The page decides how the fields are laid out.
 */
export class DraftSession {
  readonly draft: StoredDraftResponse;
  readonly edit?: EditTarget;
  readonly form: DraftForm;
  readonly sync: DraftSync;
  readonly answers: DraftAnswers;
  readonly actions: DraftActions;
  readonly suggestions: SchematicSuggestions;
  readonly lookups: ReturnType<typeof publicLookups>;
  /** What an edit changes besides its answers. */
  readonly changes?: EditChanges;
  readonly owner: boolean;
  readonly restrictions?: DraftField;
  /** The restrictions the question about a door's sizes sets, which the picker leaves out. */
  readonly #tiers: ReturnType<DraftForm["options"]>;
  readonly #files?: DraftFiles;
  readonly #hold?: string;

  draftId = $state("");
  saved = $state(false);
  snapshot: DraftSnapshot;
  /** The list of the draft's files, once it is mounted. */
  attachments = $state.raw<{
    selection(): AttachmentSelection;
    finishFileChanges(): Promise<boolean>;
  }>();
  /**
   * The detail fields that are open; the others show as their toggle button alone. One with a
   * problem stays open.
   */
  readonly openDetails = new SvelteSet<string>();

  constructor(options: Options) {
    const { api, draft, edit } = options;
    this.draft = draft;
    this.edit = edit;
    this.#files = options.files;
    this.#hold = options.hold;
    this.owner = draft.viewer.role !== "editor";
    this.form = new DraftForm(options.manifest, draft, options.options);
    this.draftId = draft.id;
    this.saved = !options.unsaved;
    this.sync = new DraftSync(draft, {
      transport: draftTransport(
        api,
        options.unsaved
          ? {
              origin: "web",
              category: draft.category,
              source_build_id: draft.source_build_id,
              client_capabilities: WEB_CAPABILITIES,
            }
          : undefined,
      ),
      unsaved: options.unsaved,
      hold: options.hold,
      onChange: (next) => (this.snapshot = next),
      onSaved: (next) => {
        this.draftId = next.id;
        this.saved = true;
        options.onSaved?.(next);
      },
      storage: typeof sessionStorage === "undefined" ? null : sessionStorage,
    });
    this.snapshot = $state.raw(this.sync.snapshot);
    this.changes = edit && new EditChanges(edit, options.baseUrl);
    this.answers = new DraftAnswers({
      form: this.form,
      sync: this.sync,
      snapshot: () => this.snapshot,
      editions: () => this.conflicts.selectedEditions,
      error: (field): string | undefined => this.validation.fieldError(field),
      onEdit: (field) => this.actions.clearIssues(field.id),
    });
    this.actions = new DraftActions({
      api,
      sync: this.sync,
      changes: this.changes,
      attachments: () => this.attachments,
      blocked: (): boolean => this.validation.held,
      onStopped: () => options.onStopped?.(),
      onFinished: options.onFinished,
      onDiscarded: options.onDiscarded,
    });
    this.suggestions = new SchematicSuggestions(this.answers, (field) => this.visible(field));
    this.lookups = publicLookups(api, draft.source_build_id);
    this.restrictions = this.form.field("restrictions");
    this.#tiers =
      this.restrictions && this.form.field("door_form")
        ? this.form.options(this.restrictions).filter((option) => option.door_form != null)
        : [];
    // Answers the draft came with and fields staff asked about start open.
    for (const field of this.shownFields)
      if (
        (field.detail || field.control === "duration") &&
        (this.form.display(field, this.answers.value(field)) !== null ||
          edit?.requested?.fields[field.id] !== undefined)
      )
        this.openDetails.add(field.id);
  }

  get values(): DraftSnapshot["values"] {
    return this.snapshot.values;
  }

  get readonly(): boolean {
    return !this.draft.viewer.can_edit || this.actions.submitting;
  }

  readonly additions = $derived.by(() => this.attachments?.selection());

  // Only a draft with a schematic is asked how to share it.
  readonly #sharesSchematic = $derived.by(() =>
    this.additions !== undefined
      ? this.additions.schematics.length > 0
      : (this.#files?.schematics ?? []).some((item) => !item.discarded),
  );

  visible(field: DraftField): boolean {
    return (
      this.form.visible(field, this.values) &&
      (this.#sharesSchematic || !SCHEMATIC_RIGHTS.has(field.id))
    );
  }

  readonly visibleFields = $derived.by(() =>
    this.form.sections.flatMap((section) => section.fields.filter((field) => this.visible(field))),
  );

  /** The fields with a control of their own; companions render inside their owner's. */
  readonly shownFields = $derived.by(() =>
    this.visibleFields.filter((field) => !this.form.companion(field)),
  );

  /** The oldest Java release with every component in the main schematic, once its analysis loads. */
  oldestRelease = $state.raw<OldestRelease>();

  /** What the schematic says about the versions: a hint until one is claimed, then only a contradiction. */
  readonly releaseNote = $derived.by(() => {
    if (!this.oldestRelease) return undefined;
    const before = claimsBefore(this.form, this.values, this.oldestRelease.release);
    return before === false
      ? undefined
      : { contradicted: before === true, text: m.draftOldestRelease(this.oldestRelease) };
  });

  readonly conflicts = $derived.by(() =>
    compatibilityConflicts(this.form, this.values, this.visibleFields, this.edit?.testedReleases),
  );

  readonly validation = $derived.by(() =>
    validateDraft({
      form: this.form,
      fields: this.shownFields,
      snapshot: this.snapshot,
      local: this.answers.unsaved,
      attempted: this.actions.attempted,
      attemptIssues: this.actions.issues,
      unresolved: this.draft.unresolved_fields ?? [],
      compatibilityIssues: this.conflicts.compatibilityIssues,
    }),
  );

  /** Whether something stops the field's answer from being saved or submitted. */
  issue(field: DraftField): boolean {
    return (
      this.validation.fieldError(field) !== undefined ||
      this.answers.unsaved.has(field.id) ||
      this.snapshot.conflicts.has(field.id)
    );
  }

  /** What the edit changes, as `Diff` rows. */
  readonly diff = $derived.by(
    () =>
      this.changes?.diff(
        this.form.changes(this.draft.source_answers ?? {}, this.values),
        this.additions,
      ) ?? [],
  );

  readonly #restrictionTags = $derived.by(() =>
    partition(readStrings(this.values.restrictions), (tag) => this.#isTier(tag)),
  );

  /** How a field's control reads and changes its answer. */
  control(field: DraftField) {
    const { answers } = this;
    const choices = answers.available(field);
    if (field !== this.restrictions)
      return {
        value: answers.value(field),
        choices,
        onedit: (value: Parameters<DraftAnswers["edit"]>[1], when: "idle" | "now") =>
          answers.edit(field, value, when),
      };
    const [tiers, picked] = this.#restrictionTags;
    return {
      value: picked,
      choices: choices.filter((option) => !this.#isTier(option.value)),
      onedit: (value: Parameters<DraftAnswers["edit"]>[1], when: "idle" | "now") =>
        answers.edit(field, [...tiers, ...readStrings(value)], when),
    };
  }

  #isTier(tag: string): boolean {
    return this.#tiers.some((option) => option.value === tag);
  }

  /** What the questions about a door's sizes need from the other answers. */
  readonly expansion = $derived.by(() => {
    const { values, restrictions, answers } = this;
    const [tags, picked] = this.#restrictionTags;
    const document = readExpansion(values.door_expansion);
    return {
      measured: (["opening_width", "opening_height", "opening_depth"] as const).map((id) => {
        const size = values[id];
        return typeof size === "number" && Number.isInteger(size) && size > 0 ? size : null;
      }) as Opening,
      unbounded: OPENING_AXES.some((axis) => {
        const size = readAxis(document, axis);
        return size.kind === "adjustable" && size.maximum_kind === "unbounded";
      }),
      tiers: this.#tiers,
      tags,
      ontags: (next: string[]) => {
        if (restrictions) answers.edit(restrictions, [...picked, ...next], "now");
      },
      review: this.lookups.reviewExpansion,
    };
  });

  approximate(field: DraftField) {
    const { answers } = this;
    const flag = this.form.companionOf(field.approximate_field);
    return (
      flag && {
        checked: answers.value(flag) === true,
        onchange: (checked: boolean) => answers.edit(flag, checked || null, "now"),
      }
    );
  }

  proposals(field: DraftField) {
    const { answers } = this;
    const names = this.form.companionOf(field.proposals_field);
    return (
      names && {
        names: readStrings(answers.value(names)),
        onchange: (next: string[]) => answers.edit(names, next, "now"),
      }
    );
  }

  /** Focus left a field, so what was typed there is ready to save. */
  leaveField(): void {
    if (this.#hold === undefined) void this.sync.flush();
  }

  /** Start saving, and bring back what the tab kept of the edit's other changes. */
  connect(): () => void {
    this.changes?.restore(this.sync.key);
    return this.sync.connect(window);
  }

  /** Keep the edit's changes besides its answers in this tab. Call it from an effect. */
  keep(): void {
    this.changes?.keep(this.#hold ?? this.draftId);
  }
}
