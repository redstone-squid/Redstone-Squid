import { cva, type VariantProps } from "class-variance-authority";

/** The colors and states of a boxed button. `Button` and `IconButton` add its size and shape. */
export const boxStyles = cva(
  [
    "relative inline-flex cursor-pointer items-center justify-center border",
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
        success:
          "border-success bg-success font-semibold text-on-success hover:not-disabled:not-aria-disabled:opacity-90 disabled:border-line disabled:bg-surface-muted data-disabled:border-line data-disabled:bg-surface-muted",
        danger:
          "border-danger bg-danger font-semibold text-on-danger hover:not-disabled:not-aria-disabled:opacity-90 disabled:border-line disabled:bg-surface-muted data-disabled:border-line data-disabled:bg-surface-muted",
      },
    },
  },
);

export type BoxVariant = NonNullable<VariantProps<typeof boxStyles>["variant"]>;
export type BoxSize = "md" | "sm" | "xs";

export const iconSizes: Record<BoxSize, string> = {
  md: "size-4.5",
  sm: "size-4",
  xs: "size-3.5",
};
