<script lang="ts">
  import { onMount } from "svelte";
  import * as m from "@/locales/messages.gen";
  import FieldGroup from "@/ui/forms/FieldGroup.svelte";
  import ListField from "@/ui/forms/ListField.svelte";
  import SelectField from "@/ui/forms/SelectField.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { blankHandle, MAX_HANDLES, platformOptions, type HandleRow } from "./handles";

  /**
   * Rows for accounts and links, each a platform with a username, ID or address. In a form they
   * post as `handle_platform`, `handle_text` and, with `staff`, `handle_visibility`, paired by
   * position. Without JavaScript there are three blank rows and no way to add more.
   */
  type Props = {
    rows: HandleRow[];
    /** Offer who may see each, for staff. */
    staff?: boolean;
    error?: string | null;
    disabled?: boolean;
    onedit?: () => void;
  };
  let { rows = $bindable(), staff = false, error, disabled = false, onedit }: Props = $props();
  let hydrated = $state(false);
  onMount(() => {
    hydrated = true;
  });
  const spare = Array.from({ length: 3 }, blankHandle);
  const platforms = platformOptions();
  const visibilities = [
    { value: "public", label: m.personHandlePublic() },
    { value: "staff", label: m.personHandleStaff() },
  ];
</script>

{#snippet fields(row: HandleRow)}
  <Layout pattern="cluster" align="start">
    <SelectField
      name="handle_platform"
      label={m.personHandlePlatform()}
      options={platforms}
      width="sm"
      {disabled}
      bind:value={row.platform}
      onchange={onedit}
    />
    <TextField
      name="handle_text"
      label={m.personHandleValue()}
      placeholder={row.platform === "" ? m.personHandleExample() : undefined}
      maxlength={2048}
      autocapitalize="off"
      spellcheck={false}
      class="min-w-0 flex-1 basis-56"
      {disabled}
      bind:value={row.text}
      oninput={onedit}
    />
    {#if staff}
      <SelectField
        name="handle_visibility"
        label={m.personHandleVisibility()}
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
    label={m.personHandles()}
    hint={m.personHandlesHint()}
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
      add: m.personHandleAdd(),
      remove: (row) => m.personHandleRemove({ row }),
      rowLabel: (n) => m.personHandleRow({ n }),
      removed: (n) => m.personHandleRemoved({ n }),
    }}
  >
    {#snippet row(item: HandleRow)}{@render fields(item)}{/snippet}
  </ListField>
{:else}
  <FieldGroup label={m.personHandles()} hint={m.personHandlesHint()} {error}>
    <Layout pattern="stack" gap="md">
      {#each [...rows, ...spare].slice(0, MAX_HANDLES) as item, index (index)}{@render fields(
          item,
        )}{/each}
    </Layout>
  </FieldGroup>
{/if}
