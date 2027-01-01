<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import Pencil from "@lucide/svelte/icons/pencil";
  import { tick, type Snippet } from "svelte";
  import IconButton from "@/ui/actions/IconButton.svelte";
  import { cn } from "@/ui/cn";
  import { isComposing } from "@/ui/forms/field";

  /**
   * A fact in an `EditableList`. Clicking anywhere on it opens `editor` in its place; its check
   * button, or Enter in a single-line box, closes it again. `changed` highlights an edit that
   * isn't saved yet, and `compared` a difference from an earlier version. `action` is a second
   * button, such as commenting on the fact.
   */
  type Props = {
    label: string;
    editLabel: string;
    doneLabel: string;
    open: boolean;
    changed?: boolean;
    compared?: boolean;
    action?: Snippet;
    disabled?: boolean;
    ontoggle: (open: boolean) => void;
    editor: Snippet;
    children: Snippet;
  };
  let {
    label,
    editLabel,
    doneLabel,
    open,
    changed = false,
    compared = false,
    action,
    disabled = false,
    ontoggle,
    editor,
    children,
  }: Props = $props();
  let row = $state<HTMLElement>();

  async function toggle(opening: boolean) {
    ontoggle(opening);
    await tick();
    row
      ?.querySelector<HTMLElement>(
        opening ? "dd :is(input:not([type=hidden]), select, textarea, button)" : "button",
      )
      ?.focus();
  }

  function onkeydown(event: KeyboardEvent) {
    if (
      event.key === "Enter" &&
      !event.defaultPrevented &&
      !isComposing(event) &&
      event.target instanceof HTMLInputElement &&
      event.target.role !== "combobox"
    ) {
      event.preventDefault();
      void toggle(false);
    }
  }
</script>

<div
  bind:this={row}
  class={cn(
    "relative flex items-start gap-2 py-1 ps-3 pe-1 first:rounded-t-md last:rounded-b-md",
    changed || compared
      ? cn("forced-highlight", changed ? "bg-warning-soft" : "bg-info-soft")
      : !open && "hover:bg-surface-muted",
  )}
>
  {#if open}
    <dt class="sr-only">{label}</dt>
    <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
    <dd class="flex min-w-0 flex-1 items-start gap-2" {onkeydown}>
      <div class="min-w-0 flex-1 py-2">{@render editor()}</div>
      <IconButton
        icon={Check}
        variant="quiet"
        size="sm"
        label={doneLabel}
        onclick={() => void toggle(false)}
      />
    </dd>
  {:else}
    <dt class="w-28 shrink-0 py-1.5 text-sm text-fg-muted">{label}</dt>
    <dd class="flex min-w-0 flex-1 items-start gap-2">
      <div class="min-w-0 flex-1 py-1">{@render children()}</div>
      <!-- The button covers the row, so clicking anywhere on it opens the editor. -->
      <IconButton
        icon={Pencil}
        variant="quiet"
        size="sm"
        class="static text-fg-muted after:absolute after:inset-0"
        {disabled}
        label={editLabel}
        onclick={() => void toggle(true)}
      />
      {#if action}<div class="relative">{@render action()}</div>{/if}
    </dd>
  {/if}
</div>
