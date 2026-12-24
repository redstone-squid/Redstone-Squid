<script lang="ts">
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Combobox from "@/ui/forms/Combobox.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import type { ComboboxOption } from "@/ui/forms/field";

  /**
   * One published build, found by searching the catalogue by name, creator or number. The
   * value is the build's ID, or null for none. `search` lists matches; `describe` names the
   * build already chosen, which the search has not returned yet.
   */
  type Props = {
    label: string;
    hint?: string;
    error?: string;
    disabled?: boolean;
    value: number | null;
    search: (query: string, signal: AbortSignal) => Promise<ComboboxOption[]>;
    describe: (id: number) => Promise<ComboboxOption>;
    onedit: (id: number | null) => void;
  };
  let { label, hint, error, disabled = false, value, search, describe, onedit }: Props = $props();
  const id = $props.id();

  let chosen = $state<ComboboxOption[]>([]);
  $effect(() => {
    const id = value;
    if (id === null || chosen.some((option) => option.value === String(id))) return;
    // Until the name arrives, the choice reads as its number.
    chosen = [{ value: String(id), label: m.draftBuildNumber({ id }) }];
    void describe(id).then(
      (option) => {
        if (value === id) chosen = [option];
      },
      () => undefined,
    );
  });
</script>

<Layout pattern="stack" gap="sm">
  <Combobox
    {id}
    name="earlier_version"
    {label}
    {hint}
    {error}
    {disabled}
    load={search}
    selected={chosen}
    value={value === null ? "" : String(value)}
    placeholder={m.draftBuildSearch()}
    labels={{
      toggle: m.draftShowOptions(),
      noResults: m.draftBuildNoMatches(),
      loading: m.draftLoadingOptions(),
      error: m.draftOptionsFailed(),
      remove: (name) => m.draftRemoveOption({ label: name }),
    }}
    onchange={(next) => {
      const id = Number(next);
      onedit(Number.isSafeInteger(id) && id > 0 ? id : null);
    }}
  />
  {#if value !== null}
    <Button
      size="sm"
      {disabled}
      onclick={() => {
        onedit(null);
        // The button goes with the choice.
        document.getElementById(id)?.focus();
      }}>{m.draftBuildNone()}</Button
    >
  {/if}
</Layout>
