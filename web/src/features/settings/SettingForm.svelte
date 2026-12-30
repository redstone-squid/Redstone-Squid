<script lang="ts">
  import type { Snippet } from "svelte";
  import { postInPlace } from "@/api-client/post-in-place";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Text from "@/ui/content/Text.svelte";
  import type { SaveState } from "@/ui/feedback/save-state";
  import SaveStatus from "@/ui/feedback/SaveStatus.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { saveLabels } from "./save-labels";

  /**
   * One setting chosen from a list, saved as soon as `value` changes. `children` holds the
   * field, bound to the same `value`. It posts `intent` and the field to the page; a failed save
   * puts the last saved choice back. Without JavaScript it shows a Save button. For an on/off
   * setting use `SettingSwitch`.
   */
  type Props = { intent: string; value: string; children: Snippet };
  let { intent, value = $bindable(), children }: Props = $props();

  let saved = value;
  let saving = false;
  let saveState = $state<SaveState>("idle");
  let error = $state<string | undefined>();
  let form: HTMLFormElement;

  $effect(() => {
    if (value !== saved) void save();
  });

  async function save(): Promise<void> {
    if (saving) return;
    saving = true;
    saveState = "saving";
    error = undefined;
    try {
      // Arrow keys can move through several choices during one save, so end on the last.
      while (value !== saved) {
        const sent = value;
        await postInPlace(form);
        saved = sent;
      }
      saveState = "saved";
    } catch (caught) {
      value = saved;
      saveState = "idle";
      error = (caught as Error).message;
    }
    saving = false;
  }
</script>

<form method="post" bind:this={form}>
  <input type="hidden" name="intent" value={intent} />
  <Layout pattern="stack" gap="md">
    {@render children()}
    <div class="not-noscript:hidden">
      <Button type="submit" variant="primary">{m.settingsSave()}</Button>
    </div>
    {#if error}
      <div role="alert"><Text size="sm" tone="danger">{error}</Text></div>
    {:else if saveState !== "idle"}
      <SaveStatus state={saveState} labels={saveLabels()} />
    {/if}
  </Layout>
</form>
