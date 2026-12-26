<script lang="ts">
  import Info from "@lucide/svelte/icons/info";
  import type { Snippet } from "svelte";
  import ButtonBase from "@/ui/actions/ButtonBase.svelte";
  import Popover from "./Popover.svelte";

  /**
   * An (i) after a label, heading or word that opens a short explanation. It follows the
   * text's size, up to 18px, and never makes the line taller. `label` names the button, such as "About
   * door size". As in `Popover`, `children` must be phrasing content the reader can do without.
   */
  let { label, children }: { label: string; children: Snippet } = $props();
</script>

<!-- A box exactly one line tall centers the icon on the text's first line. -->
<span class="inline-flex h-lh items-center align-top"
  ><Popover {children}
    >{#snippet trigger(props)}<ButtonBase
        {...props}
        {label}
        icon={Info}
        iconSize="size-[1.15em] max-h-4.5 max-w-4.5"
        class="hit-area-after relative inline-flex cursor-pointer rounded-xs text-fg-muted hover:text-fg"
      />{/snippet}</Popover
  ></span
>
