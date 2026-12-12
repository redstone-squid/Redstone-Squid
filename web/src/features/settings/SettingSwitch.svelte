<script lang="ts">
  import { onMount } from "svelte";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import type { SaveState } from "@/ui/feedback/save-state";
  import SaveStatus from "@/ui/feedback/SaveStatus.svelte";
  import Switch from "@/ui/forms/Switch.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { postInPlace } from "@/api-client/post-in-place";

  /**
   * One setting that applies as soon as it changes. It is a form posting `intent`, `fields`,
   * and `enabled` to the page, so without JavaScript it shows a Save button. Hydrated, it saves
   * in place and shows the result beside the switch; a failed save flips the switch back.
   *
   * `reload` submits the form normally instead, for a change the rest of the page depends on,
   * such as hiding the profile.
   */
  type Props = {
    intent: string;
    label: string;
    hint?: string;
    checked: boolean;
    fields?: Record<string, string>;
    reload?: boolean;
    disabled?: boolean;
  };
  let {
    intent,
    label,
    hint,
    checked: initial,
    fields = {},
    reload = false,
    disabled = false,
  }: Props = $props();

  // The switch starts from the server's value and then belongs to the visitor.
  // svelte-ignore state_referenced_locally
  let checked = $state(initial);
  let saveState = $state<SaveState>("idle");
  let error = $state<string | undefined>();
  let hydrated = $state(false);
  let form: HTMLFormElement | undefined = $state();
  onMount(() => (hydrated = true));

  async function save(): Promise<void> {
    if (form === undefined) return;
    if (reload) {
      form.requestSubmit();
      return;
    }
    saveState = "saving";
    error = undefined;
    try {
      await postInPlace(form);
      saveState = "saved";
    } catch (caught) {
      checked = !checked;
      saveState = "idle";
      error = (caught as Error).message;
    }
  }
</script>

<form method="post" bind:this={form}>
  <input type="hidden" name="intent" value={intent} />
  <Layout pattern="stack" gap="sm">
    {#each Object.entries(fields) as [name, value] (name)}
      <input type="hidden" {name} {value} />
    {/each}
    <Switch
      name="enabled"
      {label}
      {hint}
      {error}
      {disabled}
      bind:checked
      pending={saveState === "saving"}
      onchange={hydrated ? save : undefined}
    />
    {#if !hydrated}
      <div><Button type="submit" size="sm" {disabled}>{m.settingsSave()}</Button></div>
    {:else if saveState === "saved"}
      <SaveStatus
        state={saveState}
        labels={{
          idle: "",
          dirty: "",
          saving: m.settingsSaving(),
          saved: m.settingsSaved(),
          offline: m.errorOffline(),
          error: m.errorGeneric(),
          conflict: m.errorConflict(),
        }}
      />
    {/if}
  </Layout>
</form>
