<script lang="ts" module>
  import { cva, type VariantProps } from "class-variance-authority";

  const buttonStyles = cva(
    [
      "relative inline-flex cursor-pointer items-center justify-center gap-2 rounded-sm border",
      "no-underline transition-[background-color,border-color] duration-fast ease-standard",
      "active:not-disabled:not-aria-disabled:shadow-pressed",
      // Becoming disabled is instant: a fade reads as a flicker when a move disables a button.
      "disabled:cursor-not-allowed disabled:text-fg-muted disabled:transition-none",
      "aria-disabled:cursor-not-allowed",
      "data-disabled:text-fg-muted data-disabled:transition-none",
    ],
    {
      variants: {
        variant: {
          primary:
            "border-accent bg-accent font-semibold text-on-accent hover:not-disabled:not-aria-disabled:border-accent-hover hover:not-disabled:not-aria-disabled:bg-accent-hover disabled:border-line disabled:bg-surface-muted data-disabled:border-line data-disabled:bg-surface-muted",
          secondary:
            "border-line-strong bg-surface font-medium text-fg hover:not-disabled:not-aria-disabled:bg-surface-muted disabled:border-line disabled:bg-surface-muted data-disabled:border-line data-disabled:bg-surface-muted",
          quiet:
            "border-transparent bg-transparent font-medium text-fg hover:not-disabled:not-aria-disabled:bg-surface-muted",
          danger:
            "border-danger bg-danger font-semibold text-on-danger hover:not-disabled:not-aria-disabled:opacity-90 disabled:border-line disabled:bg-surface-muted data-disabled:border-line data-disabled:bg-surface-muted",
        },
        // Sizes below `md` are drawn smaller than a touch target; `hit-area` makes up the rest.
        size: {
          md: "min-h-control px-4 py-2 text-sm",
          sm: "min-h-control-sm px-3 py-1.5 text-sm pointer-coarse:hit-area",
          xs: "min-h-7 gap-1.5 px-2 py-0.5 text-sm pointer-coarse:hit-area",
        },
        iconOnly: { true: "aspect-square px-0 py-0", false: "" },
      },
      compoundVariants: [
        { iconOnly: true, size: "md", class: "w-control" },
        { iconOnly: true, size: "sm", class: "w-control-sm" },
        { iconOnly: true, size: "xs", class: "w-7" },
      ],
      defaultVariants: { variant: "secondary", size: "md", iconOnly: false },
    },
  );
  type BoxVariants = VariantProps<typeof buttonStyles>;
  type ButtonVariants = {
    variant?: BoxVariants["variant"] | "inline";
    size?: BoxVariants["size"];
  };

  // Without a box, the text's own edge lines up with what is above and below it.
  const inlineStyles = cva(
    [
      "hit-area-text relative inline-flex cursor-pointer items-baseline gap-1 rounded-xs",
      "disabled:cursor-not-allowed disabled:text-fg-muted disabled:no-underline",
      "aria-disabled:cursor-not-allowed data-disabled:text-fg-muted data-disabled:no-underline",
    ],
    {
      variants: {
        iconOnly: {
          true: "text-fg-muted hover:not-disabled:text-fg",
          false:
            "text-fg underline decoration-line-strong underline-offset-[0.2em] hover:not-disabled:not-aria-disabled:decoration-fg",
        },
      },
    },
  );
</script>

<script lang="ts">
  import type { LucideIcon } from "@lucide/svelte";
  import ExternalLink from "@lucide/svelte/icons/external-link";
  import type { Snippet } from "svelte";
  import type { HTMLAnchorAttributes, HTMLButtonAttributes } from "svelte/elements";
  import { cn } from "@/ui/cn";
  import VisuallyHidden from "@/ui/content/VisuallyHidden.svelte";
  import Spinner from "@/ui/feedback/Spinner.svelte";

  /**
   * A command, or with `href` a link styled as one. Use it for navigation that reads as an
   * action, such as "Submit a build"; use `Link` inside text. `md` suits a form's main
   * actions, `sm` toolbars and the header, and `xs` actions repeated on list rows. A region
   * shows at most one bordered or filled button, the `primary` one if any; rarer actions go
   * in a More `Menu` or use `quiet`, so the main action stands out.
   *
   * `inline` has no box: it takes the size of the text around it and ignores `size`. Use it in
   * a sentence, or for a minor action under a field, such as "Clear".
   *
   * `pending` keeps the button focusable but ignores clicks and form submission, swaps the
   * start icon for a spinner, and announces `pendingLabel`. A disabled link renders without
   * an `href`. `iconOnly` hides the text and requires `label`, which becomes its name.
   * `externalLabel` marks a link to another site as `Link` does, with the external icon as
   * the end icon unless `iconEnd` is given. `iconClass` styles the start icon, such as filling
   * it. `badge` is a short count on the top end corner, such as unread notifications; it is
   * hidden from assistive technology, so say it in `label`. An empty badge is hidden but kept,
   * so a script can fill `[data-badge]` later.
   */
  type Props = ButtonVariants &
    Omit<HTMLButtonAttributes, "children"> &
    Omit<HTMLAnchorAttributes, keyof HTMLButtonAttributes | "children"> & {
      href?: string;
      icon?: LucideIcon;
      iconClass?: string;
      iconEnd?: LucideIcon;
      iconOnly?: boolean;
      label?: string;
      externalLabel?: string;
      pending?: boolean;
      pendingLabel?: string;
      fullWidth?: boolean;
      badge?: string;
      children?: Snippet;
    };
  let {
    href,
    variant,
    size = "md",
    icon: StartIcon,
    iconClass: startIconClass,
    iconEnd,
    iconOnly = false,
    label,
    externalLabel,
    pending = false,
    pendingLabel,
    fullWidth = false,
    badge,
    disabled = false,
    type = "button",
    class: className,
    onclick,
    children,
    ...rest
  }: Props = $props();
  const classes = $derived(
    variant === "inline"
      ? inlineStyles({ iconOnly, className })
      : buttonStyles({
          variant,
          size,
          iconOnly,
          className: cn(fullWidth && "w-full", className),
        }),
  );
  const iconSize = $derived(
    variant === "inline"
      ? "size-[1.15em] max-h-4.5 max-w-4.5 self-center"
      : size === "xs"
        ? "size-3.5"
        : size === "sm"
          ? "size-4"
          : "size-[1.125rem]",
  );
  const externalNote = $derived(
    href !== undefined && externalLabel !== undefined ? ` (${externalLabel})` : undefined,
  );
  const EndIcon = $derived(iconEnd ?? (externalNote === undefined ? undefined : ExternalLink));
  const name = $derived(iconOnly && label !== undefined ? label + (externalNote ?? "") : undefined);
</script>

{#snippet content()}
  {#if pending}<Spinner
      class={variant === "inline" ? "self-center" : undefined}
    />{:else if StartIcon}<StartIcon
      class={cn("shrink-0", iconSize, startIconClass)}
      aria-hidden="true"
    />{/if}{#if !iconOnly}{@render children?.()}{/if}{#if EndIcon}<EndIcon
      class={cn("shrink-0", iconSize)}
      aria-hidden="true"
    />{/if}{#if externalNote !== undefined && !iconOnly}<VisuallyHidden
      >{externalNote}</VisuallyHidden
    >{/if}{#if badge !== undefined}<span
      data-badge
      class="absolute -end-0.5 -top-0.5 min-w-5 rounded-full border-2 border-surface forced-highlight bg-accent px-1 text-center text-xs leading-4 font-semibold text-on-accent tabular-nums empty:hidden"
      aria-hidden="true">{badge}</span
    >{/if}
{/snippet}

{#if href !== undefined}
  <a
    href={disabled ? undefined : href}
    role={disabled ? "link" : undefined}
    aria-disabled={disabled ? "true" : undefined}
    data-disabled={disabled ? "" : undefined}
    aria-label={name}
    rel={externalNote === undefined ? undefined : "noreferrer"}
    class={classes}
    onclick={onclick as HTMLAnchorAttributes["onclick"]}
    {...rest as HTMLAnchorAttributes}>{@render content()}</a
  >
{:else}
  <button
    {type}
    {disabled}
    aria-disabled={pending ? "true" : undefined}
    aria-label={name}
    class={classes}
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
