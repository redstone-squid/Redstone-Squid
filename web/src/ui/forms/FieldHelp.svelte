<script lang="ts">
  import Info from "@lucide/svelte/icons/info";
  import Popover from "@/ui/overlays/Popover.svelte";
  import type { FieldHelp } from "./field";

  /** The "?" after a field's label that opens its `help`. Renders nothing without one. */
  let { help }: { help: FieldHelp | undefined } = $props();
</script>

<!-- The negative margin centers the button on the label's first line without growing it. -->
{#if help}<span class="-my-2 inline-flex"
    ><Popover
      trigger={{
        label: help.label,
        icon: Info,
        iconOnly: true,
        variant: "quiet",
        size: "sm",
      }}>{help.text}</Popover
    ></span
  >{/if}
