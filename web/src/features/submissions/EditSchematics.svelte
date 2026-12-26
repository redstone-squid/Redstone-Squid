<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import type { EditChanges } from "./edit-changes.svelte";
  import SchematicSharingField from "./SchematicSharingField.svelte";

  /**
   * What an edit does with the build's schematics, and who can download the ones it adds.
   * Only the draft's `owner` decides either; anyone else sees the current state and is told so.
   */
  type Props = {
    changes: EditChanges;
    /** Whether the edit adds a schematic. */
    adding: boolean;
    owner: boolean;
    disabled: boolean;
  };
  let { changes, adding, owner, disabled }: Props = $props();
  const { visibilityField, licenseField, rightsField } = $derived(changes);
</script>

{#each changes.schematics as item (item.id)}
  <SchematicSharingField
    schematic={item}
    licenses={licenseField?.options ?? []}
    licenseHint={licenseField?.help_text ?? undefined}
    rightsLabel={rightsField?.label ?? m.draftSchematic()}
    {owner}
    {disabled}
    bind:plan={() => changes.plan(item.id), (plan) => changes.setPlan(item.id, plan)}
  />
{/each}
{#if !owner}
  {#if adding || changes.schematics.length > 0}
    <span class="text-fg-muted">{m.draftSchematicOwnerDecides()}</span>
  {/if}
{:else if adding && visibilityField && licenseField && rightsField}
  <SelectField
    {disabled}
    label={visibilityField.label}
    hint={visibilityField.help_text ?? undefined}
    options={visibilityField.options}
    bind:value={changes.visibility}
  />
  {#if changes.visibility === "public_download"}
    <SelectField
      {disabled}
      label={licenseField.label}
      hint={licenseField.help_text ?? undefined}
      options={licenseField.options}
      placeholder={licenseField.label}
      bind:value={changes.license}
    />
    <CheckField {disabled} label={rightsField.label} bind:checked={changes.attested} />
  {/if}
{/if}
