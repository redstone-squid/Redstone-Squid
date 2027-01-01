<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import type { EditChanges } from "./edit-changes.svelte";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import LaunchesField from "./LaunchesField.svelte";
  import SchematicSharingField from "./SchematicSharingField.svelte";

  /**
   * What an edit does with the build's schematics, and how the ones it adds are shared.
   * Only the draft's `owner` decides either; anyone else sees the current state and is told so.
   */
  type Props = {
    changes: EditChanges;
    /** Whether the edit adds a schematic. */
    adding: boolean;
    owner: boolean;
    /** Whether the build is a flying machine, which may need to be told how to start. */
    flies: boolean;
    disabled: boolean;
  };
  let { changes, adding, owner, flies, disabled }: Props = $props();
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
  {#if flies && owner && changes.plan(item.id).action !== "remove"}
    <Disclosure
      summary={m.draftLaunchOf({ name: m.draftSchematicNumber({ id: item.id }) })}
      open={item.launches.length > 0}
    >
      <LaunchesField
        {disabled}
        value={changes.launches(item)}
        onedit={(launches) => changes.setLaunches(item.id, launches)}
      />
    </Disclosure>
  {/if}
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
  {/if}
  {#if changes.visibility !== "reviewer_only"}
    <CheckField {disabled} label={rightsField.label} bind:checked={changes.attested} />
  {/if}
{/if}
