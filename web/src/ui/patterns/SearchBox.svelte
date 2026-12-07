<script lang="ts">
  import CircleAlert from "@lucide/svelte/icons/circle-alert";
  import Search from "@lucide/svelte/icons/search";
  import Button from "@/ui/actions/Button.svelte";
  import { cn } from "@/ui/cn";
  import Autocomplete from "@/ui/forms/Autocomplete.svelte";
  import type { FieldHelp, SuggestionSource } from "@/ui/forms/field";
  import { fieldErrorClass } from "@/ui/forms/styles";
  import TextField from "@/ui/forms/TextField.svelte";

  /**
   * A search form that submits `name` (default `q`) to `action` with GET, so results have a
   * URL and it works without JavaScript. `hidden` keeps other query parameters, such as the
   * scope and view, across a new search. `suggestions` turns the field into an
   * `Autocomplete`. `compact` hides the field label visually and uses an icon-only submit
   * button, and makes the field small; for a plain input the button sits inside its border.
   * Once hydrated, a button named `clearLabel` empties the field without submitting the form.
   * `error`, such as the server rejecting the query's syntax, shows under the whole form so the
   * submit button stays level with the field; only the plain field is marked invalid by it.
   */
  type Props = {
    action: string;
    name?: string;
    value?: string;
    label: string;
    help?: FieldHelp;
    placeholder?: string;
    submitLabel: string;
    clearLabel: string;
    hidden?: [string, string][];
    error?: string;
    suggestions?: SuggestionSource;
    compact?: boolean;
    live?: boolean;
    "aria-label"?: string;
    class?: string;
  };
  let {
    action,
    name = "q",
    value = "",
    label,
    help,
    placeholder,
    submitLabel,
    clearLabel,
    hidden = [],
    error,
    suggestions,
    compact = false,
    live = false,
    "aria-label": landmarkLabel,
    class: className,
  }: Props = $props();
  const labelVisibility = $derived(compact ? "hidden" : "visible");
  const uid = $props.id();
  const errorId = `${uid}-error`;
  const invalid = $derived(error !== undefined && error !== "");
</script>

{#snippet submitIcon()}
  <button
    type="submit"
    aria-label={submitLabel}
    class="grid w-control-sm shrink-0 cursor-pointer place-items-center rounded-sm text-fg-muted hover:bg-surface-muted hover:text-fg focus-visible:-outline-offset-3"
  >
    <Search class="size-4" aria-hidden="true" />
  </button>
{/snippet}

<search aria-label={landmarkLabel} class={cn("block min-w-0", className)}>
  <form
    data-live-search={live || undefined}
    method="get"
    {action}
    class="flex min-w-0 items-end gap-2"
  >
    {#each hidden as [key, hiddenValue], index (index)}
      <input type="hidden" name={key} value={hiddenValue} />
    {/each}
    {#if suggestions}
      <Autocomplete
        class="min-w-0 flex-1"
        {name}
        {value}
        {label}
        {help}
        {labelVisibility}
        {placeholder}
        load={suggestions.load}
        labels={suggestions.labels}
        clearable
        {clearLabel}
        icon={compact ? undefined : Search}
        size={compact ? "sm" : "md"}
      />
    {:else}
      <TextField
        class="min-w-0 flex-1"
        maxlength={live ? 1000 : undefined}
        type="search"
        enterkeyhint="search"
        autocapitalize="none"
        autocorrect="off"
        spellcheck={false}
        size={compact ? "sm" : "md"}
        trailing={compact ? submitIcon : undefined}
        icon={compact ? undefined : Search}
        clearable
        {clearLabel}
        {name}
        {value}
        {label}
        {help}
        {labelVisibility}
        {placeholder}
        aria-invalid={invalid ? "true" : undefined}
        aria-describedby={invalid ? errorId : undefined}
      />
    {/if}
    {#if compact && suggestions}
      <Button type="submit" icon={Search} iconOnly label={submitLabel} size="sm" />
    {:else if !compact}
      <Button type="submit" variant="primary">{submitLabel}</Button>
    {/if}
  </form>
  {#if invalid}
    <p id={errorId} class={cn(fieldErrorClass, "mt-1.5")}>
      <CircleAlert class="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />{error}
    </p>
  {/if}
</search>
