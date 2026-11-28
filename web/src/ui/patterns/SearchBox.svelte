<script lang="ts">
  import Search from "@lucide/svelte/icons/search";
  import Button from "@/ui/actions/Button.svelte";
  import { cn } from "@/ui/cn";
  import Autocomplete from "@/ui/forms/Autocomplete.svelte";
  import type { SuggestionSource } from "@/ui/forms/field";
  import TextField from "@/ui/forms/TextField.svelte";

  /**
   * A search form that submits `name` (default `q`) to `action` with GET, so results have a
   * URL and it works without JavaScript. `hidden` keeps other query parameters, such as the
   * scope and view, across a new search. `suggestions` turns the field into an
   * `Autocomplete`. `compact` hides the field label visually and uses an icon-only submit button.
   * For a plain input, the button sits inside the field border.
   * Once hydrated, a button named `clearLabel` empties the field without submitting the form.
   */
  type Props = {
    action: string;
    name?: string;
    value?: string;
    label: string;
    placeholder?: string;
    submitLabel: string;
    clearLabel: string;
    hidden?: [string, string][];
    suggestions?: SuggestionSource;
    compact?: boolean;
    "aria-label"?: string;
    class?: string;
  };
  let {
    action,
    name = "q",
    value = "",
    label,
    placeholder,
    submitLabel,
    clearLabel,
    hidden = [],
    suggestions,
    compact = false,
    "aria-label": landmarkLabel,
    class: className,
  }: Props = $props();
  const labelVisibility = $derived(compact ? "hidden" : "visible");
</script>

{#snippet submitIcon()}
  <button
    type="submit"
    aria-label={submitLabel}
    class="grid w-control shrink-0 cursor-pointer place-items-center rounded-sm text-fg-muted hover:bg-surface-muted hover:text-fg focus-visible:-outline-offset-3"
  >
    <Search class="size-4" aria-hidden="true" />
  </button>
{/snippet}

<search aria-label={landmarkLabel} class={cn("block min-w-0", className)}>
  <form method="get" {action} class="flex min-w-0 items-end gap-2">
    {#each hidden as [key, hiddenValue], index (index)}
      <input type="hidden" name={key} value={hiddenValue} />
    {/each}
    {#if suggestions}
      <Autocomplete
        class="min-w-0 flex-1"
        {name}
        {value}
        {label}
        {labelVisibility}
        {placeholder}
        load={suggestions.load}
        labels={suggestions.labels}
        clearable
        {clearLabel}
        icon={compact ? undefined : Search}
      />
    {:else}
      <TextField
        class="min-w-0 flex-1"
        type="search"
        enterkeyhint="search"
        autocapitalize="none"
        autocorrect="off"
        spellcheck={false}
        trailing={compact ? submitIcon : undefined}
        icon={compact ? undefined : Search}
        clearable
        {clearLabel}
        {name}
        {value}
        {label}
        {labelVisibility}
        {placeholder}
      />
    {/if}
    {#if compact && suggestions}
      <Button type="submit" icon={Search} iconOnly label={submitLabel} />
    {:else if !compact}
      <Button type="submit" variant="primary">{submitLabel}</Button>
    {/if}
  </form>
</search>
