<script lang="ts">
  import Search from "@lucide/svelte/icons/search";
  import { tick } from "svelte";
  import * as m from "@/locales/messages.gen";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import type { Destination } from "@/ui/lib/hotkeys";
  import Dialog from "@/ui/overlays/Dialog.svelte";
  import QuickSearchResults, { openNumberedBuild } from "./QuickSearchResults.svelte";
  import { searchRoute } from "./search-route";

  /** The header's search in a dialog, for when its field is off screen or in a closed menu. */
  type Props = { commands: Destination[]; apiBaseUrl: string };
  let { commands, apiBaseUrl }: Props = $props();
  let open = $state(false);
  let value = $state("");
  let trigger: HTMLElement | undefined;
  let body = $state<HTMLElement>();
  const { action } = searchRoute.form(["q"]);

  export function show(from?: HTMLElement): void {
    if (open) return;
    trigger = from;
    value = "";
    open = true;
  }

  async function runAction(run: () => void): Promise<void> {
    // The action may open another dialog or move focus, so this one goes first.
    open = false;
    await tick();
    setTimeout(run);
  }
</script>

<Dialog
  bind:open
  title={m.navSearch()}
  closeLabel={m.quickSearchClose()}
  returnFocus={() => trigger}
>
  <div bind:this={body}>
    <Layout pattern="stack" gap="sm">
      <form method="get" {action} onsubmit={(event) => openNumberedBuild(event, value)}>
        <TextField
          type="search"
          name="q"
          enterkeyhint="search"
          icon={Search}
          label={m.searchTitle()}
          labelVisibility="hidden"
          placeholder={m.quickSearchFilter()}
          width="full"
          bind:value
        />
      </form>
      <QuickSearchResults {commands} {apiBaseUrl} text={value} root={body} onaction={runAction} />
    </Layout>
  </div>
</Dialog>
