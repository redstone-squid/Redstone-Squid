<script lang="ts">
  import Plus from "@lucide/svelte/icons/plus";
  import Search from "@lucide/svelte/icons/search";
  import { onMount, type Snippet } from "svelte";
  import Button from "@/ui/actions/Button.svelte";
  import InlineButton from "@/ui/actions/InlineButton.svelte";
  import { cn } from "@/ui/cn";
  import { isComposing, type ChoiceOption, type FieldMessages } from "./field";
  import FieldGroup from "./FieldGroup.svelte";
  import FieldHelp from "./FieldHelp.svelte";
  import { boxClass, boxInputClass, checkboxClass } from "./styles";

  /**
   * One choice (`radio`) or several (`checkbox`) from up to about seven options, in a
   * fieldset named by `label`. `value` is a string for radios and a string array for
   * checkboxes. Arrow keys move between radios natively.
   *
   * With `search`, a `list` of more than eight options gains a box once hydrated that narrows
   * the options shown by label, and the options scroll. Chosen options stay shown, and hidden
   * ones keep their state and still submit. Enter in the box picks the first match and clears
   * the box, rather than submitting the form. Prefer this to `Combobox` in a panel that is itself a popup, such
   * as a filter's.
   *
   * Consecutive options with the same `group` are listed under that group's heading.
   *
   * `list` stacks the options, `inline` wraps short ones in a row, and `cards` shows each
   * option as a selectable tile, optionally in fixed `columns` from the small breakpoint.
   *
   * `add` ends a `list` with a row for naming a new option, `addValue`: a plus where the box
   * would be and a borderless field, so it reads as one more option. With `submit`, a button of
   * that name appears once the field has text and submits the surrounding form.
   *
   * `followUp` asks something more under each option whose value is in `for`, while it is
   * chosen. Its fields submit either way, so ignore them unless their option was chosen.
   */
  type Props = Omit<FieldMessages, "width"> & {
    type?: "radio" | "checkbox";
    name: string;
    options: ChoiceOption[];
    value?: string | string[];
    variant?: "list" | "inline" | "cards";
    columns?: 2 | 3 | 4;
    required?: boolean;
    clearLabel?: string;
    disabled?: boolean;
    /** `focusOnOpen` puts focus in the search box when its popover opens or its options load. */
    search?: { label: string; empty: string; focusOnOpen?: boolean };
    onchange?: (value: string | string[]) => void;
    add?: { label: string; name: string; maxlength?: number; submit?: string };
    addValue?: string;
    followUp?: { for: string[]; content: Snippet<[ChoiceOption]> };
    /** A small picture before each label. */
    picture?: Snippet<[ChoiceOption]>;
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
    clearLabel,
    disabled,
    search,
    onchange,
    add,
    addValue = $bindable(""),
    followUp,
    picture,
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
  const needle = $derived(searching ? query.trim().toLocaleLowerCase() : "");
  const checkedValues = $derived(new Set(Array.isArray(value) ? value : [value]));
  const shown = (option: ChoiceOption) =>
    needle === "" ||
    checkedValues.has(option.value) ||
    option.label.toLocaleLowerCase().includes(needle);
  const none = $derived(searching && !options.some(shown));
  // Runs of options sharing a group, keeping each option's index for its id.
  const sections = $derived(
    options.reduce<{ group?: string; items: { option: ChoiceOption; index: number }[] }[]>(
      (runs, option, index) => {
        const last = runs.at(-1);
        if (last !== undefined && last.group === option.group) last.items.push({ option, index });
        else runs.push({ group: option.group, items: [{ option, index }] });
        return runs;
      },
      [],
    ),
  );

  // Browsers apply `autofocus` as a popover opens, before options that load on opening arrive.
  function focusLoaded(input: HTMLInputElement): void {
    if (search?.focusOnOpen !== true) return;
    const popup = input.closest("[popover]");
    if (popup?.matches(":popover-open") && !popup.contains(document.activeElement)) input.focus();
  }

  function pickFirst(event: KeyboardEvent): void {
    if (event.key !== "Enter" || isComposing(event)) return;
    event.preventDefault();
    if (needle === "") return;
    const index = options.findIndex(
      (option) => option.disabled !== true && shown(option) && !checkedValues.has(option.value),
    );
    if (index === -1) return;
    // A click checks the option and fires its change event, as picking it by hand would.
    document.getElementById(`${groupId}-${index}`)?.click();
    query = "";
  }

  function toggle(option: string, checked: boolean): void {
    if (type === "radio") value = option;
    else {
      const current = Array.isArray(value) ? value : [];
      value = checked
        ? options
            .map((item) => item.value)
            .filter((item) => item === option || checkedValues.has(item))
        : current.filter((item) => item !== option);
    }
    onchange?.(value);
  }
</script>

{#snippet choice(option: ChoiceOption, index: number)}
  <!-- Beside the label, since a press inside it would pick the option. -->
  {#if option.help}
    <span hidden={!shown(option)} class="flex min-w-0 items-start gap-1">
      {@render control(option, index, false)}
      <FieldHelp help={option.help} />
    </span>
  {:else}
    {@render control(option, index, !shown(option))}
  {/if}
  {#if followUp?.for.includes(option.value)}
    <!-- CSS shows it, so it also works in forms that never hydrate. -->
    <div
      class={cn(
        "min-w-0 [:not(:has(:checked))+&]:hidden",
        variant === "cards" ? "order-last col-span-full" : "border-s-2 border-line ps-4",
      )}
      hidden={!shown(option)}
    >
      {@render followUp.content(option)}
    </div>
  {/if}
{/snippet}

{#snippet control(option: ChoiceOption, index: number, hidden: boolean)}
  {@const optionId = `${groupId}-${index}`}
  {@const describedBy = [
    ...(option.description === undefined ? [] : [`${optionId}-description`]),
    ...(option.count === undefined ? [] : [`${optionId}-count`]),
  ]}
  <label
    for={optionId}
    {hidden}
    class={cn(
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
      checked={checkedValues.has(option.value)}
      required={type === "radio" ? required : undefined}
      disabled={option.disabled === true || disabled === true}
      aria-invalid={invalid}
      aria-labelledby={`${optionId}-label`}
      aria-describedby={describedBy.length > 0 ? describedBy.join(" ") : undefined}
      class={cn(checkboxClass, variant === "cards" && "focus-visible:outline-none")}
      onchange={(event) => toggle(option.value, event.currentTarget.checked)}
    />
    <span class="grid min-w-0 gap-0.5">
      <span id={`${optionId}-label`} class="flex items-center gap-2 font-medium">
        {#if option.icon}<option.icon
            class="size-4 shrink-0 text-fg-muted"
            aria-hidden="true"
          />{/if}
        {@render picture?.(option)}
        {option.label}
      </span>
      {#if option.description !== undefined}<span
          id={`${optionId}-description`}
          class="text-xs text-fg-muted">{option.description}</span
        >{/if}
    </span>
    {#if option.count !== undefined}
      <span id={`${optionId}-count`} class="ms-auto text-sm text-fg-muted tabular-nums"
        >{option.count}</span
      >
    {/if}
  </label>
{/snippet}

<FieldGroup {...frame} compound id={groupId} {hint} {error} class={cn("@container", className)}>
  {#if searching}
    <div class={cn(boxClass, "mb-3 items-center gap-2 ps-3")}>
      <Search class="size-4 shrink-0 text-fg-muted" aria-hidden="true" />
      <!-- Unnamed, so the form never submits it. -->
      <!-- svelte-ignore a11y_autofocus (Only enabled inside a popover opened by the visitor.) -->
      <input
        type="search"
        autofocus={search?.focusOnOpen}
        {@attach focusLoaded}
        bind:value={query}
        aria-label={search?.label}
        placeholder={search?.label}
        {disabled}
        onkeydown={pickFirst}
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
    {#each sections as section, sectionIndex (sectionIndex)}
      {#if section.group === undefined}
        {#each section.items as { option, index } (option.value)}
          {@render choice(option, index)}
        {/each}
      {:else}
        {@const headingId = `${groupId}-group-${sectionIndex}`}
        <div
          role="group"
          aria-labelledby={headingId}
          hidden={!section.items.some(({ option }) => shown(option))}
          class="grid gap-3 not-first:mt-2"
        >
          <p id={headingId} class="text-xs font-semibold text-fg-muted">{section.group}</p>
          {#each section.items as { option, index } (option.value)}
            {@render choice(option, index)}
          {/each}
        </div>
      {/if}
    {/each}
    {#if clearLabel !== undefined && type === "radio" && !required && value}
      <InlineButton class="justify-self-start" {disabled} onclick={() => toggle("", false)}
        >{clearLabel}</InlineButton
      >
    {/if}
    {#if none}<p class="text-sm text-fg-muted">{search?.empty}</p>{/if}
  </div>
  {#if add !== undefined}
    <!-- Inset like the options of a scrolling list, which leave room for their focus rings. -->
    <div
      class={cn(
        "flex min-w-0 items-center gap-2.5 rounded-xs",
        "has-focus-visible:outline-3 has-focus-visible:outline-offset-3 has-focus-visible:outline-focus",
        searching && "px-1",
      )}
    >
      <Plus class="size-4.5 shrink-0 text-fg-muted" aria-hidden="true" />
      <input
        name={add.name}
        bind:value={addValue}
        {disabled}
        maxlength={add.maxlength}
        autocomplete="off"
        aria-label={add.label}
        placeholder={add.label}
        class={cn(boxInputClass, "min-h-control-sm font-medium text-fg placeholder:font-normal")}
      />
      {#if add.submit !== undefined && addValue.trim() !== ""}
        <Button type="submit" size="xs" variant="quiet" {disabled}>{add.submit}</Button>
      {/if}
    </div>
  {/if}
</FieldGroup>
