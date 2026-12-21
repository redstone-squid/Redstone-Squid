<script lang="ts">
  import { isEqual } from "es-toolkit";
  import { untrack } from "svelte";
  import * as m from "@/locales/messages.gen";
  import ApproximateToggle from "@/ui/forms/ApproximateToggle.svelte";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import Switch from "@/ui/forms/Switch.svelte";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import Combobox from "@/ui/forms/Combobox.svelte";
  import TextareaField from "@/ui/forms/TextareaField.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import UnitField from "@/ui/forms/UnitField.svelte";
  import CompatibilityField from "./CompatibilityField.svelte";
  import CommunityTagDefinitions from "./CommunityTagDefinitions.svelte";
  import CreditsField from "./CreditsField.svelte";
  import ExpansionField from "./ExpansionField.svelte";
  import LinksField from "./LinksField.svelte";
  import {
    readTags,
    readStrings,
    type DraftField,
    type DraftForm,
    type FieldValue,
  } from "./draft-form";
  import type { Opening } from "./expansion";
  import type { ComboboxOption } from "@/ui/forms/field";
  import BuildPickerField from "./BuildPickerField.svelte";
  import ShowcaseTagsField from "./ShowcaseTagsField.svelte";
  import type { DoorExpansionReview, DoorParameterization } from "@/generated/types.gen";

  /**
   * One manifest field as the control that suits its `control` and `value_kind`. Edits go out
   * through `onedit` (null clears the answer) once they parse and fit the field's bounds;
   * until then the typed text stays here and `onerror` reports why it is not saved.
   *
   * Companion fields render inside this control: `approximate` as an "=" / "≈" toggle at the
   * start of a measurement's box, and `proposals` as new names typed into a picker. `expansion` gives
   * the door expansion control the measured opening and a way to review its facts; it stays
   * behind a switch until the design scales. `builds` lets a build field search the catalogue.
   * `tabled` is for a cell of a FieldTable, whose headers stand in for the label.
   */
  type Props = {
    form: DraftForm;
    field: DraftField;
    tabled?: boolean;
    value: FieldValue;
    selectedEditions?: ("Java" | "Bedrock")[];
    /** The server's or the submit check's error; a local parse or bound error takes precedence. */
    error?: string | null;
    disabled?: boolean;
    onedit: (value: FieldValue | null, when: "idle" | "now") => void;
    onerror: (message: string | null) => void;
    approximate?: { checked: boolean; onchange: (checked: boolean) => void };
    proposals?: { names: string[]; onchange: (names: string[]) => void };
    expansion?: {
      measured: Opening;
      review: (doc: DoorParameterization, opening: Opening) => Promise<DoorExpansionReview>;
    };
    builds?: {
      search: (query: string, signal: AbortSignal) => Promise<ComboboxOption[]>;
      describe: (id: number) => Promise<ComboboxOption>;
    };
  };
  let {
    form,
    field,
    tabled = false,
    value,
    selectedEditions = [],
    error,
    disabled = false,
    onedit,
    onerror,
    approximate,
    proposals,
    expansion,
    builds,
  }: Props = $props();

  let local = $state<string | null>(null);
  // Expansion is rare, so its control waits behind a switch until it has an answer.
  let scales = $state(untrack(() => value != null));
  const shown = $derived(local ?? error ?? undefined);
  // A picker offers "Propose name" as the reader types, and a duration's units say what to
  // type, so neither repeats it in a hint. Expansion's switch says what its hint would.
  const hint = $derived(
    proposals || ["duration", "door_expansion"].includes(field.control)
      ? undefined
      : (field.help_text ?? undefined),
  );
  // Most fields are optional, so the few required ones carry the mark.
  const detail = $derived(field.required ? m.draftRequired() : undefined);
  const available = $derived.by(() => {
    const selected =
      field.control === "showcase_tags"
        ? readTags(value).map((tag) => tag.key)
        : readStrings(value);
    return form
      .options(field)
      .filter(
        (option) =>
          option.edition == null ||
          selectedEditions.length === 0 ||
          selectedEditions.includes(option.edition) ||
          selected.includes(option.value),
      );
  });
  const catalogue = $derived(
    available.map(({ value, label, description, build_count }) => ({
      value,
      label,
      description: [
        description,
        build_count == null ? null : m.tagsBuildCount({ count: build_count }),
      ]
        .filter(Boolean)
        .join(" "),
    })),
  );
  // Proposed names sit beside catalogue keys in one picker and are split apart on change.
  const options = $derived([
    ...catalogue,
    ...(proposals?.names ?? []).map((name) => ({ value: name, label: m.draftProposed({ name }) })),
  ]);
  function pick(next: string | string[]): void {
    if (!proposals || !Array.isArray(next)) return commit(next, "now");
    const known = new Set(catalogue.map((option) => option.value));
    commit(
      next.filter((item) => known.has(item)),
      "now",
    );
    proposals.onchange(next.filter((item) => !known.has(item)));
  }
  const comboboxLabels = {
    toggle: m.draftShowOptions(),
    noResults: m.draftNoOptions(),
    loading: m.draftLoadingOptions(),
    error: m.draftOptionsFailed(),
    remove: (label: string) => m.draftRemoveOption({ label }),
    create: (name: string) => m.draftPropose({ name }),
  };

  /** Send `next` unless it breaks the field's bounds, and report the outcome either way. */
  function commit(next: FieldValue | null, when: "idle" | "now"): void {
    const empty = next == null || next === "" || (Array.isArray(next) && next.length === 0);
    local = empty ? null : form.check(field, next);
    onerror(local);
    if (local === null) onedit(empty ? null : next, when);
  }

  function invalid(message: string): void {
    local = message;
    onerror(local);
  }

  // Text the user is typing, kept apart from the saved value so a half-typed number or a
  // trailing newline is not rewritten when the saved value comes back.
  const format = (saved: FieldValue): string =>
    field.value_kind === "string_list"
      ? readStrings(saved).join("\n")
      : typeof saved === "string" || typeof saved === "number"
        ? String(saved)
        : "";
  let text = $state(format(value));
  // Adopt a saved value that changed elsewhere, such as a resolved conflict; reading the
  // typed text untracked keeps keystrokes from re-running this.
  $effect(() => {
    const saved = format(value);
    untrack(() => {
      if (local === null && !isEqual(parseText(text) ?? null, parseText(saved) ?? null))
        text = saved;
    });
  });

  /** The answer `raw` stands for; undefined when it is not one, such as "4.5" for blocks. */
  function parseText(raw: string): FieldValue {
    const trimmed = raw.trim();
    if (field.value_kind === "string_list")
      return raw
        .split(/\r?\n/)
        .map((line) => line.trim())
        .filter(Boolean);
    if (field.control !== "number") return raw;
    if (trimmed === "") return null;
    const number = Number(trimmed.replace(",", "."));
    if (!Number.isFinite(number)) return undefined;
    return field.value_kind === "integer" && !Number.isInteger(number) ? undefined : number;
  }

  function typed(raw: string): void {
    text = raw;
    const parsed = parseText(raw);
    if (parsed === undefined)
      invalid(field.value_kind === "integer" ? m.draftErrorWholeNumber() : m.draftErrorNumber());
    else commit(parsed, "idle");
  }

  const units = [
    { id: "gt", label: m.draftUnitGameTicks(), factor: 1 },
    { id: "rt", label: m.draftUnitRedstoneTicks(), factor: 2 },
    { id: "s", label: m.draftUnitSeconds(), factor: 20 },
  ];
  let ticks = $state<number | null>(typeof value === "number" ? value : null);
  $effect(() => {
    if (local === null) ticks = typeof value === "number" ? value : null;
  });
  function timed(next: number | null): void {
    if (next !== null && !Number.isInteger(next)) invalid(m.draftErrorWholeTicks());
    else commit(next, "idle");
  }
</script>

{#if field.control === "compatibility"}
  <CompatibilityField
    label={field.label}
    {detail}
    {hint}
    error={shown}
    {disabled}
    {value}
    options={available}
    labels={comboboxLabels}
    onedit={(next) => commit(next, "now")}
    {onerror}
  />
{:else if field.control === "build" && builds}
  <BuildPickerField
    label={field.label}
    {hint}
    error={shown}
    {disabled}
    value={typeof value === "number" ? value : null}
    search={builds.search}
    describe={builds.describe}
    onedit={(next) => commit(next, "now")}
  />
{:else if field.control === "door_expansion" && expansion}
  <Switch
    label={m.draftExpansionSwitch()}
    {disabled}
    bind:checked={
      () => scales,
      (next) => {
        scales = next;
        if (!next) commit(null, "now");
      }
    }
  />
  {#if scales}
    <ExpansionField
      label={field.label}
      error={shown}
      {disabled}
      {value}
      measured={expansion.measured}
      review={expansion.review}
      onedit={(next) => commit(next, "now")}
      {onerror}
    />
  {/if}
{:else if field.control === "boolean"}
  <CheckField
    label={field.label}
    hint={field.help_text ?? undefined}
    error={shown}
    {disabled}
    checked={value === true}
    onchange={(event) => commit(event.currentTarget.checked, "now")}
  />
{:else if field.control === "choice" && form.inline(field)}
  <ChoiceGroup
    label={field.label}
    {detail}
    {hint}
    error={shown}
    name={field.id}
    variant="inline"
    {options}
    {disabled}
    value={typeof value === "string" ? value : ""}
    onchange={(next) => commit(next, "now")}
  />
{:else if field.control === "multi_choice" && form.inline(field)}
  <ChoiceGroup
    label={field.label}
    {detail}
    {hint}
    error={shown}
    type="checkbox"
    name={field.id}
    variant="inline"
    {options}
    {disabled}
    value={readStrings(value)}
    onchange={(next) => commit(next, "now")}
  />
{:else if field.control === "choice" || field.control === "multi_choice"}
  <Combobox
    label={field.label}
    {detail}
    {hint}
    error={shown}
    name={field.id}
    multiple={field.control === "multi_choice"}
    {options}
    {disabled}
    labels={comboboxLabels}
    allowCreate={proposals !== undefined}
    value={field.control === "multi_choice"
      ? [...readStrings(value), ...(proposals?.names ?? [])]
      : typeof value === "string"
        ? value
        : ""}
    onchange={pick}
  />
{:else if field.control === "links"}
  <LinksField
    label={field.label}
    {detail}
    {hint}
    error={shown}
    {disabled}
    {value}
    max={field.constraints.max_items ?? undefined}
    onedit={(next) => commit(next, "idle")}
    onerror={(message) => (message === null ? undefined : invalid(message))}
  />
{:else if field.control === "duration"}
  <UnitField
    label={field.label}
    {detail}
    error={shown}
    name={field.id}
    unitName={`${field.id}-unit`}
    {units}
    labelVisibility={tabled ? "hidden" : undefined}
    width={tabled ? "full" : undefined}
    labels={{ unit: m.draftTimeUnit() }}
    {disabled}
    bind:value={() => ticks, (next) => ((ticks = next), timed(next))}
    leading={approximate ? approximateToggle : undefined}
  />
{:else if field.control === "credits"}
  <CreditsField
    label={field.label}
    {detail}
    {hint}
    error={shown}
    {disabled}
    {value}
    max={field.constraints.max_items ?? undefined}
    onedit={(next) => commit(next, "idle")}
  />
{:else if field.control === "new_community_tags"}
  <CommunityTagDefinitions
    label={field.label}
    {value}
    error={shown}
    {disabled}
    options={form.options(form.field("community_tags") ?? field)}
    onedit={(next) => commit(next, "idle")}
    onerror={(message) => {
      local = message;
      onerror(message);
    }}
  />
{:else if field.control === "showcase_tags"}
  <ShowcaseTagsField
    label={field.label}
    {detail}
    {hint}
    error={shown}
    {disabled}
    options={available}
    labels={comboboxLabels}
    {value}
    onedit={(next, when) => commit(next, when)}
    {proposals}
  />
{:else if field.value_kind === "string_list" || (field.constraints.max_length ?? 0) > 200}
  <TextareaField
    label={field.label}
    {detail}
    {hint}
    error={shown}
    autosize
    counter={field.value_kind === "string"}
    maxlength={field.value_kind === "string"
      ? (field.constraints.max_length ?? undefined)
      : undefined}
    {disabled}
    value={text}
    oninput={(event) => typed(event.currentTarget.value)}
  />
{:else}
  <TextField
    label={field.label}
    {detail}
    {hint}
    error={shown}
    width={field.control === "number" ? "sm" : "full"}
    inputmode={field.control === "number" ? "numeric" : undefined}
    suffix={field.unit === "blocks" ? m.draftUnitBlocks() : undefined}
    maxlength={field.constraints.max_length ?? undefined}
    {disabled}
    value={text}
    oninput={(event) => typed(event.currentTarget.value)}
    leading={approximate ? approximateToggle : undefined}
  />
{/if}

{#snippet approximateToggle()}
  {#if approximate}
    <ApproximateToggle
      label={m.draftApproximate()}
      pressed={approximate.checked}
      {disabled}
      onchange={approximate.onchange}
    />
  {/if}
{/snippet}
