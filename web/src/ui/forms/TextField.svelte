<script lang="ts">
  import X from "@lucide/svelte/icons/x";
  import type { LucideIcon } from "@lucide/svelte";
  import { onMount, type Snippet } from "svelte";
  import type { HTMLInputAttributes } from "svelte/elements";
  import { cn } from "@/ui/cn";
  import type { FieldMessages } from "@/ui/forms/field";
  import FieldFrame from "./FieldFrame.svelte";
  import CharacterCount from "./CharacterCount.svelte";
  import { boxButtonClass, boxClass, boxInputClass } from "./styles";

  /**
   * A single-line text input. Numbers use `inputmode="numeric"` (or `decimal`) with the
   * default `type="text"`, since `type="number"` changes on scroll and ignores the locale.
   *
   * `prefix` and `suffix` are text beside the value, such as a unit; the suffix also
   * describes the input. `counter` shows the length against `maxlength`. `clearable` adds a
   * button named `clearLabel` that empties the field and fires `input`. `leading` and
   * `trailing` start and end the box with a control, such as an ApproximateToggle. `size="sm"` matches a
   * small `Button`, for fields in a toolbar or the header.
   */
  type Props = Omit<HTMLInputAttributes, "prefix" | "width" | "size"> &
    FieldMessages & {
      icon?: LucideIcon;
      leading?: Snippet;
      trailing?: Snippet;
      prefix?: string;
      suffix?: string;
      counter?: boolean;
      clearable?: boolean;
      clearLabel?: string;
      input?: HTMLInputElement;
      size?: "md" | "sm";
    };
  let {
    label,
    detail,
    requiredLabel,
    hint,
    help,
    error,
    labelVisibility,
    width,
    id,
    "aria-describedby": describedBy,
    "aria-invalid": invalid,
    class: className,
    icon: Glyph,
    leading,
    trailing,
    prefix,
    suffix,
    counter = false,
    clearable = false,
    clearLabel,
    value = $bindable(""),
    input = $bindable(),
    size = "md",
    maxlength,
    disabled,
    readonly,
    ...props
  }: Props = $props();
  const suffixId = $props.id();
  const text = $derived(String(value ?? ""));
  // The clear button needs JavaScript, so a server-rendered field leaves it out.
  let hydrated = $state(false);
  onMount(() => (hydrated = true));

  function clear(): void {
    if (!input) return;
    value = "";
    input.value = "";
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.focus();
  }
  /** Text beside the input, such as a unit. */
  const adornmentClass = "flex shrink-0 items-center text-fg-muted select-none";
</script>

{#snippet count()}<CharacterCount length={text.length} max={Number(maxlength)} />{/snippet}

<FieldFrame
  aside={counter && maxlength != null ? count : undefined}
  {label}
  {detail}
  {requiredLabel}
  {hint}
  {help}
  {error}
  {labelVisibility}
  {width}
  {id}
  aria-describedby={suffix === undefined
    ? describedBy
    : [describedBy, suffixId].filter(Boolean).join(" ")}
  aria-invalid={invalid}
  class={className}
>
  {#snippet children(attributes)}
    <div
      class={cn(boxClass, size === "sm" && "min-h-control-sm")}
      data-disabled={disabled === true ? "" : undefined}
      data-readonly={readonly === true ? "" : undefined}
    >
      {@render leading?.()}
      {#if Glyph}<span class={cn(adornmentClass, "ps-3")}
          ><Glyph class="size-4" aria-hidden="true" /></span
        >{/if}
      {#if prefix !== undefined}<span class={cn(adornmentClass, "ps-3")} aria-hidden="true"
          >{prefix}</span
        >{/if}
      <input
        {...props}
        {...attributes}
        {maxlength}
        {disabled}
        {readonly}
        bind:value
        bind:this={input}
        class={cn(boxInputClass, "px-3", size === "sm" ? "py-1.5" : "py-2")}
      />
      {#if suffix !== undefined}<span id={suffixId} class={cn(adornmentClass, "pe-3")}
          >{suffix}</span
        >{/if}
      {#if clearable && hydrated && text !== "" && disabled !== true && readonly !== true}<button
          type="button"
          class={cn(boxButtonClass, size === "sm" ? "w-control-sm" : "w-control")}
          aria-label={clearLabel}
          onclick={clear}><X class="size-4" aria-hidden="true" /></button
        >{/if}
      {@render trailing?.()}
    </div>
  {/snippet}
</FieldFrame>
