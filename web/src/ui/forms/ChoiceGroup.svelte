<script lang="ts">
  import Search from "@lucide/svelte/icons/search";
  import { onMount } from "svelte";
  import { cn } from "@/ui/cn";
  import type { ChoiceOption, FieldMessages } from "@/ui/forms/field";
  import FieldGroup from "./FieldGroup.svelte";
  import { boxClass, boxInputClass, checkboxClass } from "./styles";

  /**
   * One choice (`radio`) or several (`checkbox`) from up to about seven options, in a
   * fieldset named by `label`. `value` is a string for radios and a string array for
   * checkboxes. Arrow keys move between radios natively.
   *
   * With `search`, a `list` of more than eight options gains a box once hydrated that narrows
   * the options shown by label, and the options scroll. Hidden options keep their state and still submit. Prefer
   * this to `Combobox` in a panel that is itself a popup, such as a filter's.
   *
   * `list` stacks the options, `inline` wraps short ones in a row, and `cards` shows each
   * option as a selectable tile, optionally in fixed `columns` from the small breakpoint.
   */
  type Props = Omit<FieldMessages, "width"> & {
    type?: "radio" | "checkbox";
    name: string;
    options: ChoiceOption[];
    value?: string | string[];
    variant?: "list" | "inline" | "cards";
    columns?: 2 | 3 | 4;
    required?: boolean;
    disabled?: boolean;
    /** `label` names the search box; `empty` says that no option matches. */
    search?: { label: string; empty: string };
    onchange?: (value: string | string[]) => void;
    class?: string;
  };
  let {
    type = "radio",
    name,
    options,
    value = $bindable(type === "radio" ? "" : []),
    variant = "list",
    columns,
    required,
    disabled,
    search,
    onchange,
    error,
    hint,
    class: className,
    ...frame
  }: Props = $props();
  const groupId = $props.id();
  const invalid = $derived(error != null && error !== "");
  const columnClass = { 2: "@md:grid-cols-2", 3: "@md:grid-cols-3", 4: "@md:grid-cols-4" };

  let hydrated = $state(false);
  onMount(() => {
    hydrated = true;
  });
  let query = $state("");
  const searching = $derived(search !== undefined && hydrated && options.length > 8);
  const shown = (option: ChoiceOption) =>
    !searching || option.label.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase());
  const none = $derived(searching && !options.some(shown));

  const isChecked = (option: string) =>
    Array.isArray(value) ? value.includes(option) : value === option;

  function toggle(option: string, checked: boolean): void {
    if (type === "radio") value = option;
    else {
      const current = Array.isArray(value) ? value : [];
      value = checked
        ? options
            .map((item) => item.value)
            .filter((item) => item === option || current.includes(item))
        : current.filter((item) => item !== option);
    }
    onchange?.(value);
  }
</script>

<FieldGroup {...frame} compound id={groupId} {hint} {error} class={cn("@container", className)}>
  {#if searching}
    <div class={cn(boxClass, "mb-3 items-center gap-2 ps-3")}>
      <Search class="size-4 shrink-0 text-fg-muted" aria-hidden="true" />
      <!-- Unnamed, so the form never submits it. -->
      <input
        type="search"
        bind:value={query}
        aria-label={search?.label}
        aria-controls={`${groupId}-options`}
        class={cn(boxInputClass, "py-2 pe-3")}
      />
    </div>
  {/if}
  <div
    id={`${groupId}-options`}
    class={cn(
      "min-w-0",
      searching && "max-h-72 overflow-y-auto p-1",
      variant === "inline" && "flex flex-wrap gap-x-6 gap-y-3",
      variant === "list" && "grid gap-3",
      variant === "cards" && "grid gap-3",
      variant === "cards" && columns === undefined && "grid-cols-fill-tile",
      variant === "cards" && columns !== undefined && columnClass[columns],
    )}
  >
    {#each options as option, index (option.value)}
      {@const optionId = `${groupId}-${index}`}
      <label
        for={optionId}
        hidden={!shown(option)}
        class={cn(
          !shown(option) && "hidden",
          "flex min-w-0 items-start gap-2.5",
          option.disabled === true || disabled === true
            ? "cursor-not-allowed text-fg-muted"
            : "cursor-pointer",
          variant === "cards" && [
            "rounded-md border bg-surface p-4",
            invalid ? "border-danger" : "border-line-strong",
            "transition-[border-color,background-color] duration-fast ease-standard",
            "hover:not-has-disabled:border-fg-muted",
            "has-checked:border-accent has-checked:bg-accent-soft",
            "has-focus-visible:outline-3 has-focus-visible:outline-offset-3 has-focus-visible:outline-focus",
          ],
        )}
      >
        <input
          id={optionId}
          {type}
          {name}
          value={option.value}
          checked={isChecked(option.value)}
          required={type === "radio" ? required : undefined}
          disabled={option.disabled === true || disabled === true}
          aria-invalid={invalid}
          aria-labelledby={`${optionId}-label`}
          aria-describedby={option.description !== undefined
            ? `${optionId}-description`
            : undefined}
          class={cn(checkboxClass, variant === "cards" && "focus-visible:outline-none")}
          onchange={(event) => toggle(option.value, event.currentTarget.checked)}
        />
        <span class="grid min-w-0 gap-0.5">
          <span id={`${optionId}-label`} class="flex items-center gap-2 font-medium">
            {#if option.icon}<option.icon
                class="size-4 shrink-0 text-fg-muted"
                aria-hidden="true"
              />{/if}
            {option.label}
          </span>
          {#if option.description !== undefined}<span
              id={`${optionId}-description`}
              class="text-xs text-fg-muted">{option.description}</span
            >{/if}
        </span>
      </label>
    {/each}
    {#if none}<p class="text-sm text-fg-muted">{search?.empty}</p>{/if}
  </div>
</FieldGroup>
