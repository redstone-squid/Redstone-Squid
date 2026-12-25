<script lang="ts">
  import { tick } from "svelte";
  import { on } from "svelte/events";
  import { returnFocus, type Destination } from "@/ui/lib/hotkeys";
  import AnchoredPanel from "@/ui/overlays/AnchoredPanel.svelte";
  import QuickSearchResults, { openNumberedBuild } from "./QuickSearchResults.svelte";

  /**
   * Results under the header's search `field`, which the server renders and which submits to the
   * search page by itself. The panel is mounted inside `root`, the search landmark around the
   * field, and closes when focus leaves it. Escape goes back to
   * the element focused before the search.
   */
  type Props = {
    commands: Destination[];
    apiBaseUrl: string;
    field: HTMLInputElement;
    root: HTMLElement;
  };
  let { commands, apiBaseUrl, field, root }: Props = $props();
  let open = $state(false);
  let text = $state("");

  let from: Element | null = null;

  /** Omit `previous`, the element focused before the field, when the field already had focus. */
  export function show(previous?: Element | null): void {
    if (document.activeElement !== field) return;
    if (previous !== undefined) from = previous;
    text = field.value;
    open = true;
  }

  async function runAction(run: () => void): Promise<void> {
    open = false;
    await tick();
    setTimeout(run);
  }

  $effect(() => {
    const listeners = [
      on(field, "input", () => {
        show();
      }),
      on(field, "click", () => {
        show();
      }),
      on(root, "submit", (event) => {
        openNumberedBuild(event, field.value);
      }),
      on(root, "keydown", (event) => {
        if (!open || event.key !== "Escape" || event.isComposing) return;
        // Keeps the text, which Escape would otherwise clear, and the menu around the field.
        event.preventDefault();
        open = false;
        field.focus();
        returnFocus(field, from);
      }),
      on(root, "focusout", ({ relatedTarget }) => {
        // Switching to another window also takes focus, but only until the visitor returns.
        if (!document.hasFocus()) return;
        if (!(relatedTarget instanceof Node && root.contains(relatedTarget))) open = false;
      }),
    ];
    return () => {
      for (const stop of listeners) stop();
    };
  });
</script>

{#if open}
  <AnchoredPanel>
    <QuickSearchResults {commands} {apiBaseUrl} {text} {root} onaction={runAction} />
  </AnchoredPanel>
{/if}
