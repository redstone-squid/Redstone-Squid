<script lang="ts">
  import Check from "@lucide/svelte/icons/check";
  import ChevronDown from "@lucide/svelte/icons/chevron-down";
  import Plus from "@lucide/svelte/icons/plus";
  import { Combobox } from "bits-ui";
  import { onMount } from "svelte";
  import { SvelteMap } from "svelte/reactivity";
  import { cn } from "@/ui/cn";
  import Chip from "@/ui/feedback/Chip.svelte";
  import Spinner from "@/ui/feedback/Spinner.svelte";
  import { isComposing, type ComboboxOption, type FieldMessages } from "./field";
  import FieldFrame from "./FieldFrame.svelte";
  import { QueryLoader } from "./query-loader.svelte";
  import { boxClass, boxInputClass, inputClass, popupOptionClass } from "./styles";

  /**
   * Choose one value, or several with `multiple`, from a set too long for `ChoiceGroup`,
   * such as a Minecraft version or tags. Clicking the input or typing opens the list; typing filters `options`, or with `load` asks the
   * server (debounced, with an abort signal). Chosen values in `multiple` show as removable
   * chips inside the control, and Backspace in the empty input removes the last one.
   * With `labels.create(text)` the typed text is offered as a new value.
   *
   * `value` is a string, or a string array with `multiple`; `selected` gives labels for
   * values that `load` has not returned yet. Before hydration, static options render as a
   * native select and async ones as a text input, so the form still submits `name`.
   */
  type Props = FieldMessages & {
    /** The input's ID, for a caller that moves focus to it. */
    id?: string;
    name: string;
    options?: ComboboxOption[];
    load?: (query: string, signal: AbortSignal) => Promise<ComboboxOption[]>;
    selected?: ComboboxOption[];
    value?: string | string[];
    multiple?: boolean;
    placeholder?: string;
    required?: boolean;
    disabled?: boolean;
    debounceMs?: number;
    labels: {
      toggle: string;
      noResults: string;
      loading: string;
      error: string;
      remove: (label: string) => string;
      create?: (text: string) => string;
    };
    onchange?: (value: string | string[]) => void;
    class?: string;
  };
  let {
    name,
    options,
    load,
    selected = [],
    value = $bindable(),
    multiple = false,
    placeholder,
    required,
    disabled,
    debounceMs = 250,
    labels,
    onchange,
    width = multiple ? "full" : "md",
    ...frame
  }: Props = $props();

  let hydrated = $state(false);
  onMount(() => (hydrated = true));

  let open = $state(false);
  // Clicking or tapping the input opens the list; tabbing into it doesn't, so moving through a
  // form doesn't pop every list open.
  const openList = () => {
    if (disabled !== true) open = true;
  };
  let search = $state("");
  let filtering = $state(false);
  // The list anchors to the whole box, so it spans the chips and the toggle as well.
  let anchor = $state<HTMLElement | null>(null);
  // Labels of every option seen, so chips and the input can name values no longer listed.
  const seen = new SvelteMap<string, string>();
  const values = $derived(
    multiple ? (Array.isArray(value) ? value : []) : typeof value === "string" ? [value] : [],
  );
  const names = $derived(
    new Map([...selected, ...(options ?? [])].map(({ value, label }) => [value, label])),
  );
  const labelOf = (item: string) => names.get(item) ?? seen.get(item) ?? item;

  const query = $derived(search.trim());
  const needle = $derived(query.toLowerCase());
  const remote = new QueryLoader<ComboboxOption[]>(() => {
    const request = load;
    if (!request || !open || disabled) return null;
    return {
      query,
      load: async (text, signal) => {
        const items = await request(text, signal);
        if (!signal.aborted) for (const item of items) seen.set(item.value, item.label);
        return items;
      },
      debounceMs,
    };
  });
  const shown = $derived(
    load
      ? (remote.current ?? [])
      : (options ?? []).filter((option) => option.label.toLowerCase().includes(needle)),
  );
  const shownText = $derived(search !== "" || filtering ? search : labelOf(values[0] ?? ""));
  const createLabel = $derived(
    labels.create &&
      (!load || remote.status === "ready") &&
      query !== "" &&
      !values.includes(query) &&
      !names.has(query) &&
      !shown.some((option) => option.value === query || option.label.toLowerCase() === needle)
      ? labels.create(query)
      : "",
  );

  function changed(next: string | string[]): void {
    value = next;
    // The input falls back to the chosen value's label, so it also follows a value set later.
    search = "";
    filtering = false;
    onchange?.(next);
  }
  function remove(item: string): void {
    changed(values.filter((other) => other !== item));
    anchor?.querySelector("input")?.focus({ preventScroll: true });
  }

  function keydown(event: KeyboardEvent): void {
    // bits-ui skips its own selection handler when ours cancels Enter.
    if (isComposing(event)) {
      if (event.key === "Enter") event.preventDefault();
      return;
    }
    if (multiple && event.key === "Backspace" && search === "" && values.length > 0)
      remove(values.at(-1) ?? "");
  }
</script>

{#snippet list()}
  <Combobox.Portal>
    <Combobox.Content
      sideOffset={4}
      customAnchor={anchor}
      class={cn(
        "z-dropdown max-h-72 w-(--bits-floating-anchor-width) min-w-field-sm overflow-y-auto rounded-sm border border-line-strong bg-surface-raised p-1 shadow-overlay",
        "data-ending-style:opacity-0 motion-safe:transition-opacity motion-safe:duration-fast motion-safe:starting:opacity-0",
      )}
    >
      {#each shown as option, index (option.value)}
        {#if option.group !== undefined && option.group !== shown[index - 1]?.group}
          <div class="px-3 pt-2 pb-1 text-xs font-semibold text-fg-muted">{option.group}</div>
        {/if}
        <Combobox.Item
          value={option.value}
          label={option.label}
          disabled={option.disabled}
          class={cn(
            popupOptionClass,
            "grid-cols-[1fr_auto] data-disabled:cursor-not-allowed data-disabled:text-fg-muted",
          )}
        >
          {#snippet children({ selected: isSelected })}
            <span class="grid min-w-0 gap-0.5">
              <span>{option.label}</span>
              {#if option.description !== undefined}<span class="text-xs text-fg-muted"
                  >{option.description}</span
                >{/if}
            </span>
            {#if isSelected}<Check class="size-4 self-center text-accent" aria-hidden="true" />{/if}
          {/snippet}
        </Combobox.Item>
      {/each}
      {#if createLabel !== ""}
        <Combobox.Item
          value={query}
          label={query}
          class={cn(popupOptionClass, "grid-cols-[auto_1fr] items-center gap-x-2")}
        >
          <Plus class="size-4 shrink-0 text-fg-muted" aria-hidden="true" />{createLabel}
        </Combobox.Item>
      {/if}
      {#if shown.length === 0 && createLabel === ""}
        <p class="flex items-center gap-2 px-3 py-2.5 text-sm text-fg-muted" role="status">
          {#if remote.status === "failed"}{labels.error}{:else if load && remote.status !== "ready"}<Spinner
            />{labels.loading}{:else}{labels.noResults}{/if}
        </p>
      {/if}
    </Combobox.Content>
  </Combobox.Portal>
{/snippet}

<FieldFrame {...frame} {width}>
  {#snippet children(attributes)}
    {#if !hydrated && !load}
      <select
        {...attributes}
        {name}
        {multiple}
        {required}
        {disabled}
        class={cn(inputClass, "w-full", "px-3", multiple ? "min-h-24" : "min-h-control")}
      >
        {#if !multiple && placeholder !== undefined}<option value="">{placeholder}</option>{/if}
        {#each options ?? [] as option (option.value)}<option
            value={option.value}
            selected={values.includes(option.value)}
            disabled={option.disabled}>{option.label}</option
          >{/each}
      </select>
    {:else if !hydrated}
      <input
        {...attributes}
        {name}
        {required}
        {disabled}
        {placeholder}
        value={values.map(labelOf).join(", ")}
        class={cn(inputClass, "min-h-control w-full px-3")}
      />
    {:else if multiple}
      <Combobox.Root
        type="multiple"
        {name}
        {required}
        {disabled}
        bind:open
        value={values}
        onValueChange={changed}
        inputValue={search}
        onOpenChange={(next) => {
          if (!next) filtering = false;
        }}
      >
        <div
          bind:this={anchor}
          class={cn(boxClass, "flex-wrap items-center gap-1 p-1")}
          data-disabled={disabled === true ? "" : undefined}
        >
          {#each values as item (item)}
            {@const label = labelOf(item)}
            <Chip
              size="xs"
              removeLabel={disabled ? undefined : labels.remove(label)}
              onRemove={() => remove(item)}>{label}</Chip
            >
          {/each}
          <Combobox.Input
            {...attributes}
            {placeholder}
            class={cn(boxInputClass, "min-w-field-xs px-2 py-1")}
            onclick={openList}
            oninput={(event) => {
              search = event.currentTarget.value;
              filtering = true;
            }}
            onkeydown={keydown}
          >
            <!-- bits-ui fills the input with a picked item's label, which a multiple combobox
                 should clear instead, so the input shows our own search text. -->
            {#snippet child({ props })}<input {...props} value={search} />{/snippet}
          </Combobox.Input>
          <Combobox.Trigger
            aria-label={labels.toggle}
            class="grid w-9 shrink-0 cursor-pointer place-items-center self-stretch text-fg-muted hover:text-fg"
            ><ChevronDown class="size-4" aria-hidden="true" /></Combobox.Trigger
          >
        </div>
        {@render list()}
      </Combobox.Root>
    {:else}
      <Combobox.Root
        type="single"
        {name}
        {required}
        {disabled}
        bind:open
        value={values[0] ?? ""}
        onValueChange={changed}
        inputValue={shownText}
        onOpenChange={(next) => {
          if (next) return;
          // Text that chose nothing gives way to the value the form still holds.
          search = "";
          filtering = false;
        }}
      >
        <div bind:this={anchor} class={boxClass} data-disabled={disabled === true ? "" : undefined}>
          <Combobox.Input
            {...attributes}
            {placeholder}
            class={cn(boxInputClass, "px-3 py-2")}
            onclick={openList}
            onkeydown={keydown}
            oninput={(event) => {
              search = event.currentTarget.value;
              filtering = true;
            }}
          >
            <!-- bits-ui keeps the last typed text, so the input takes ours. -->
            {#snippet child({ props })}<input {...props} value={shownText} />{/snippet}
          </Combobox.Input>
          <Combobox.Trigger
            aria-label={labels.toggle}
            class="grid w-control shrink-0 cursor-pointer place-items-center text-fg-muted hover:text-fg"
            ><ChevronDown class="size-4" aria-hidden="true" /></Combobox.Trigger
          >
        </div>
        {@render list()}
      </Combobox.Root>
    {/if}
  {/snippet}
</FieldFrame>
