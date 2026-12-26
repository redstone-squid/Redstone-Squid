<script lang="ts">
  import type { ComponentProps } from "svelte";
  import Button from "@/ui/actions/Button.svelte";
  import IconButton from "@/ui/actions/IconButton.svelte";
  import type { OverlayTrigger } from "./props";

  /** The button that opens an overlay. Other props go to it, and `iconEnd` only shows beside text. */
  type Props = Omit<ComponentProps<typeof Button>, "children"> & { trigger: OverlayTrigger };
  let { trigger, iconEnd, icon, ...rest }: Props = $props();
  const look = $derived({
    variant: trigger.variant,
    size: trigger.size,
    lang: trigger.lang,
    disabled: trigger.disabled,
    class: trigger.class,
  });
</script>

{#if trigger.iconOnly === true}
  <IconButton
    {...look}
    icon={trigger.icon}
    badge={trigger.badge}
    label={trigger.name ?? trigger.label}
    {...rest}
  />
{:else}
  <Button {...look} icon={trigger.icon ?? icon} {iconEnd} aria-label={trigger.name} {...rest}
    ><span class="truncate">{trigger.label}</span></Button
  >
{/if}
