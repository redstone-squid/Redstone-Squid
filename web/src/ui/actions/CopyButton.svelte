<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import Copy from "@lucide/svelte/icons/copy";
  import { onDestroy, onMount } from "svelte";
  import Button from "@/ui/actions/Button.svelte";
  import IconButton from "@/ui/actions/IconButton.svelte";
  import { cn } from "@/ui/cn";

  /**
   * Copies `value` to the clipboard, then for two seconds shows `copiedLabel` (or `failedLabel`)
   * and announces it. It stays hidden until hydrated, so visitors without
   * JavaScript need another way to copy. To show the value too, use `CopyField`.
   */
  type Props = {
    value: string;
    label: string;
    copiedLabel: string;
    failedLabel: string;
    variant?: "secondary" | "quiet";
    size?: "xs" | "sm" | "md";
    iconOnly?: boolean;
    class?: string;
  };
  let {
    value,
    label,
    copiedLabel,
    failedLabel,
    variant = "secondary",
    size = "sm",
    iconOnly = false,
    class: className,
  }: Props = $props();

  let hydrated = $state(false);
  let result = $state<"copied" | "failed">();
  let timer: ReturnType<typeof setTimeout> | undefined;
  onMount(() => {
    hydrated = true;
  });
  onDestroy(() => {
    clearTimeout(timer);
  });

  async function copy(): Promise<void> {
    // Copying is idempotent, so a repeat click restarts the feedback instead of being blocked.
    clearTimeout(timer);
    result = undefined;
    try {
      await navigator.clipboard.writeText(value);
      result = "copied";
    } catch {
      result = "failed";
    }
    timer = setTimeout(() => {
      result = undefined;
    }, 2000);
  }
  const icon = $derived(result === "copied" ? Check : Copy);
  const message = $derived(
    result === "copied" ? copiedLabel : result === "failed" ? failedLabel : "",
  );
</script>

{#if iconOnly}
  <IconButton hidden={!hydrated} {variant} {size} {label} {icon} onclick={copy} class={className} />
{:else}
  <Button hidden={!hydrated} {variant} {size} {icon} onclick={copy} class={className}>
    <!-- The labels share one grid cell, so the button keeps the width of the longest. The name
       stays `label`; the outcome is announced through the status region. -->
    <span class="grid">
      {#each [[label, undefined], [copiedLabel, "copied"], [failedLabel, "failed"]] as const as [text, state], index (index)}
        <span
          class={cn("col-start-1 row-start-1", result !== state && "opacity-0")}
          aria-hidden={state === undefined ? undefined : "true"}>{text}</span
        >
      {/each}
    </span>
  </Button>
{/if}
<span role="status" class="sr-only">{message}</span>
