<script lang="ts">
  import { onMount } from "svelte";
  import type { SelectOption } from "./field";
  import FieldGroup from "./FieldGroup.svelte";
  import ListField from "./ListField.svelte";
  import SelectField from "./SelectField.svelte";
  import TextField from "./TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { blankHandle, MAX_HANDLES, type HandleRow } from "./handle-rows";

  /**
   * Rows for accounts and links, each a platform with a username, ID or address. In a form they
   * post as `handle_platform`, `handle_text` and, with `visibilities`, `handle_visibility`, paired
   * by position. `onedit` runs once a field is left or a row removed. Without JavaScript there are three blank rows and no way to add more.
   */
  type Props = {
    rows: HandleRow[];
    labels: {
      label: string;
      hint: string;
      platform: string;
      value: string;
      example: string;
      visibility: string;
      add: string;
      remove: (row: string) => string;
      rowLabel: (n: number) => string;
      removed: (n: number) => string;
    };
    /** The platforms, where "" reads the platform from a web address. */
    platforms: SelectOption[];
    /** Who may see each, for staff to choose. */
    visibilities?: SelectOption[];
    error?: string | null;
    disabled?: boolean;
    onedit?: () => void;
  };
  let {
    rows = $bindable(),
    labels,
    platforms,
    visibilities,
    error,
    disabled = false,
    onedit,
  }: Props = $props();
  let hydrated = $state(false);
  onMount(() => {
    hydrated = true;
  });
  const spare = Array.from({ length: 3 }, blankHandle);
</script>

{#snippet fields(row: HandleRow)}
  <Layout pattern="cluster" align="start">
    <SelectField
      name="handle_platform"
      label={labels.platform}
      options={platforms}
      width="sm"
      {disabled}
      bind:value={row.platform}
      onchange={onedit}
    />
    <TextField
      name="handle_text"
      label={labels.value}
      placeholder={row.platform === "" ? labels.example : undefined}
      maxlength={2048}
      autocapitalize="off"
      spellcheck={false}
      class="min-w-0 flex-1 basis-56"
      {disabled}
      bind:value={row.text}
      onchange={onedit}
    />
    {#if visibilities !== undefined}
      <SelectField
        name="handle_visibility"
        label={labels.visibility}
        options={visibilities}
        width="sm"
        {disabled}
        bind:value={row.visibility}
      />
    {/if}
  </Layout>
{/snippet}

{#if hydrated}
  <ListField
    label={labels.label}
    hint={labels.hint}
    {error}
    bind:items={
      () => rows,
      (next) => {
        rows = next;
        onedit?.();
      }
    }
    newItem={blankHandle}
    max={MAX_HANDLES}
    labels={{
      add: labels.add,
      remove: labels.remove,
      rowLabel: labels.rowLabel,
      removed: labels.removed,
    }}
  >
    {#snippet row(item: HandleRow)}{@render fields(item)}{/snippet}
  </ListField>
{:else}
  <FieldGroup label={labels.label} hint={labels.hint} {error}>
    <Layout pattern="stack" gap="md">
      {#each [...rows, ...spare].slice(0, MAX_HANDLES) as item, index (index)}{@render fields(
          item,
        )}{/each}
    </Layout>
  </FieldGroup>
{/if}
