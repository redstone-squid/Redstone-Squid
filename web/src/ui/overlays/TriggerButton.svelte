<script lang="ts">
  import ChevronDown from "@lucide/svelte/icons/chevron-down";
  import type { ComponentProps } from "svelte";
  import Button from "@/ui/actions/Button.svelte";
  import ButtonBase from "@/ui/actions/ButtonBase.svelte";
  import IconButton from "@/ui/actions/IconButton.svelte";
  import { cn } from "@/ui/cn";
  import Avatar from "@/ui/data/Avatar.svelte";
  import type { OverlayTrigger } from "./props";

  /** The button that opens an overlay. Other props go to it, and `iconEnd` only shows beside text. */
  type Props = Omit<ComponentProps<typeof Button>, "children" | "class"> & {
    trigger: OverlayTrigger;
    class?: string;
  };
  let { trigger, iconEnd, icon, class: className, ...rest }: Props = $props();
  const look = $derived({
    lang: trigger.lang,
    disabled: trigger.disabled,
    class: cn(trigger.class, className),
  });
</script>

{#if trigger.iconOnly === true}
  <IconButton
    {...look}
    variant={trigger.variant}
    size={trigger.size}
    icon={trigger.icon}
    badge={trigger.badge}
    label={trigger.name ?? trigger.label}
    {...rest}
  />
{:else if trigger.variant === "text"}
  <ButtonBase
    {...look}
    class={cn(
      "relative inline-flex min-h-control-sm max-w-full cursor-pointer items-center gap-1.5 rounded-xs text-sm font-medium text-fg-muted pointer-coarse:hit-area",
      "hover:not-disabled:text-fg disabled:cursor-not-allowed",
      look.class,
    )}
    icon={trigger.icon ?? icon}
    iconEnd={ChevronDown}
    iconSize="size-4"
    aria-label={trigger.name}
    {...rest}><span class="truncate">{trigger.label}</span></ButtonBase
  >
{:else if trigger.variant === "segment"}
  <ButtonBase
    {...look}
    class={cn(
      "relative flex min-h-7.5 max-w-full cursor-pointer items-center gap-1.5 rounded-xs px-3 text-sm font-medium hover:text-fg pointer-coarse:hit-area",
      trigger.current ? "forced-highlight bg-selected text-fg" : "text-fg-muted",
      look.class,
    )}
    iconEnd={ChevronDown}
    iconSize="size-4"
    aria-label={trigger.name}
    {...rest}><span class="truncate">{trigger.label}</span></ButtonBase
  >
{:else}
  <Button
    {...look}
    variant={trigger.variant}
    size={trigger.size}
    icon={trigger.icon ?? icon}
    {iconEnd}
    aria-label={trigger.name}
    {...rest}
    >{#if trigger.avatar}<Avatar {...trigger.avatar} size="sm" priority />{/if}<span
      class="truncate">{trigger.label}</span
    ></Button
  >
{/if}
