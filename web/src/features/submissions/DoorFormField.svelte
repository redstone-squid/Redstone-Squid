<script lang="ts">
  import type { ChoiceOptionResponse } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import type { DraftField } from "./draft-form";

  /**
   * Whether a door is one size, expandable or tileable, and which tier of it. The tier is stored
   * as a restriction tag, so the restriction picker leaves those tags to this control.
   */
  type Props = {
    field: DraftField;
    value: string | null;
    error?: string;
    disabled?: boolean;
    /** The restrictions that belong to a kind of door. */
    tiers: ChoiceOptionResponse[];
    /** The chosen restrictions among `tiers`. */
    tags: string[];
    /** Whether a listed size has no upper limit, which makes an expandable door infinite. */
    unbounded: boolean;
    onchange: (kind: string | null) => void;
    ontags: (tags: string[]) => void;
  };
  let {
    field,
    value,
    error,
    disabled = false,
    tiers,
    tags,
    unbounded,
    onchange,
    ontags,
  }: Props = $props();

  const offered = $derived(
    tiers.filter((option) => option.door_form === value && option.value !== value),
  );
  const tier = $derived(
    offered.find((option) => tags.includes(option.value))?.value ??
      (value === "expandable" && unbounded ? "infinitely_expandable" : ""),
  );

  /** Tag the door with `tag`, if the catalogue has it, in place of its other tier. */
  const choose = (tag: string) => ontags(tiers.some((option) => option.value === tag) ? [tag] : []);
</script>

<Layout pattern="stack">
  <ChoiceGroup
    label={field.label}
    help={field.help_text == null
      ? undefined
      : { label: m.draftHelpAbout({ label: field.label }), text: field.help_text }}
    name={field.id}
    variant="inline"
    clearLabel={m.draftClear()}
    {error}
    {disabled}
    options={field.options.map(({ value: kind, label }) => ({ value: kind, label }))}
    value={value ?? ""}
    onchange={(next) => {
      const kind = String(next);
      onchange(kind === "" ? null : kind);
      choose(kind);
    }}
  />
  {#if value !== null && offered.length > 0}
    <ChoiceGroup
      label={value === "expandable" ? m.draftScalingLimit() : m.draftScalingTiles()}
      name={`${field.id}-tier`}
      clearLabel={m.draftClear()}
      {disabled}
      options={offered.map(({ value: tag, label, description }) => ({
        value: tag,
        label,
        description: description ?? undefined,
      }))}
      value={tier}
      onchange={(next) => choose(next === "" ? value : String(next))}
    />
  {/if}
</Layout>
