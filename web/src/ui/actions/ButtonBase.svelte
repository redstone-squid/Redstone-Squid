<script lang="ts">
  import ExternalLink from "@lucide/svelte/icons/external-link";
  import type { HTMLAnchorAttributes } from "svelte/elements";
  import { cn } from "@/ui/cn";
  import VisuallyHidden from "@/ui/content/VisuallyHidden.svelte";
  import Spinner from "@/ui/feedback/Spinner.svelte";
  import type { ButtonBaseProps } from "./props";

  /**
   * How every button behaves, without a look: `Button`, `InlineButton` and `InfoTip` pass their
   * own `class`. Use one of those instead.
   *
   * `pending` keeps the button focusable but ignores clicks and form submission, swaps the
   * start icon for a spinner, and announces `pendingLabel`. A disabled link renders without
   * an `href`. `externalLabel` marks a link to another site as `Link` does, with the external
   * icon as the end icon unless `iconEnd` is given. `label` names a button that shows only an
   * icon. `iconSize` is a class for both icons, and `iconClass` styles the start icon alone.
   */
  type Props = ButtonBaseProps & { label?: string; iconSize: string; iconClass?: string };
  let {
    href,
    icon: StartIcon,
    iconClass,
    iconSize,
    iconEnd,
    label,
    externalLabel,
    pending = false,
    pendingLabel,
    disabled = false,
    type = "button",
    onclick,
    children,
    ...rest
  }: Props = $props();
  const externalNote = $derived(
    href !== undefined && externalLabel !== undefined ? ` (${externalLabel})` : undefined,
  );
  const EndIcon = $derived(iconEnd ?? (externalNote === undefined ? undefined : ExternalLink));
  const name = $derived(label === undefined ? undefined : label + (externalNote ?? ""));
</script>

{#snippet content()}
  {#if pending}<Spinner />{:else if StartIcon}<StartIcon
      class={cn("shrink-0", iconSize, iconClass)}
      aria-hidden="true"
    />{/if}{@render children?.()}{#if EndIcon}<EndIcon
      class={cn("shrink-0", iconSize)}
      aria-hidden="true"
    />{/if}{#if externalNote !== undefined && name === undefined}<VisuallyHidden
      >{externalNote}</VisuallyHidden
    >{/if}
{/snippet}

{#if href !== undefined}
  <a
    tabindex={pending && !disabled ? 0 : undefined}
    href={disabled || pending ? undefined : href}
    role={disabled || pending ? "link" : undefined}
    aria-disabled={disabled || pending ? "true" : undefined}
    data-disabled={disabled ? "" : undefined}
    aria-label={name}
    rel={externalNote === undefined ? undefined : "noreferrer"}
    onclick={disabled || pending ? undefined : (onclick as HTMLAnchorAttributes["onclick"])}
    {...rest as HTMLAnchorAttributes}>{@render content()}</a
  >
{:else}
  <button
    {type}
    {disabled}
    aria-disabled={pending ? "true" : undefined}
    aria-label={name}
    onclick={(event) => {
      if (pending) event.preventDefault();
      else onclick?.(event);
    }}
    {...rest}>{@render content()}</button
  >
{/if}
{#if pendingLabel !== undefined}<span class="sr-only" role="status"
    >{pending ? pendingLabel : ""}</span
  >{/if}
