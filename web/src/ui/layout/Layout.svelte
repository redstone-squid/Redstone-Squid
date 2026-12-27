<script lang="ts" module>
  import { cva, type VariantProps } from "class-variance-authority";

  const layoutStyles = cva("min-w-0", {
    variants: {
      pattern: {
        stack: "grid content-start",
        cluster: "flex",
        split: "flex",
        grid: "grid",
        panes: "grid",
        // The padding leaves room for focus rings and run labels, which
        // scrolling would clip, and the margins take it back.
        strip: "-mx-2 -my-4 grid grid-flow-col overflow-x-auto px-2 py-4",
        center: "grid place-content-center",
      },
      min: {
        none: "",
        tile: "grid-cols-fill-tile",
        "tile-pair": "grid-cols-pair-tile",
        card: "grid-cols-fill-card",
        "card-wide": "grid-cols-fill-card-wide",
      },
      // `panes` stretch across the row instead of leaving empty columns for more items.
      paneMin: {
        none: "",
        tile: "grid-cols-fit-tile",
        "tile-pair": "grid-cols-fit-tile",
        card: "grid-cols-fit-card",
        "card-wide": "grid-cols-fit-card-wide",
      },
      // Five tiles or three cards fill a wide row, at the default gap.
      stripMin: {
        none: "",
        tile: "auto-cols-[max(11rem,calc((100%-4rem)/5))]",
        card: "auto-cols-[max(16rem,calc((100%-2rem)/3))]",
      },
      columns: { none: "", 2: "grid-cols-2" },
      gap: {
        none: "",
        "2xs": "gap-1",
        xs: "gap-2",
        sm: "gap-3",
        md: "gap-4",
        lg: "gap-6",
        xl: "gap-8",
      },
      rowGap: {
        none: "",
        "2xs": "gap-y-1",
        xs: "gap-y-2",
        sm: "gap-y-3",
        md: "gap-y-4",
        lg: "gap-y-6",
        xl: "gap-y-8",
      },
      align: {
        none: "",
        start: "items-start",
        center: "items-center",
        end: "items-end",
        baseline: "items-baseline",
        stretch: "items-stretch",
      },
      justify: { none: "", start: "justify-start", end: "justify-end", between: "justify-between" },
      wrap: { true: "flex-wrap", false: "flex-nowrap", none: "" },
      list: { true: "list-none", false: "" },
    },
  });
  type Variants = VariantProps<typeof layoutStyles>;
  type Pattern = NonNullable<Variants["pattern"]>;
  type Options = {
    gap?: NonNullable<Variants["gap"]>;
    /** Replaces `gap` between rows only. */
    rowGap?: Exclude<NonNullable<Variants["rowGap"]>, "none">;
    min?: Exclude<NonNullable<Variants["min"]>, "none">;
    /** Exactly this many equal `grid` columns at every width, in place of `min`. */
    columns?: Exclude<NonNullable<Variants["columns"]>, "none">;
    align?: Exclude<NonNullable<Variants["align"]>, "none">;
    justify?: Exclude<NonNullable<Variants["justify"]>, "none">;
    /** Whether a `cluster` or `split` row wraps; off keeps a thumbnail beside its name. */
    wrap?: boolean;
  };
  const PATTERN_DEFAULTS = {
    stack: { gap: "lg" },
    cluster: { gap: "sm", align: "center" },
    split: { gap: "md", align: "center", justify: "between" },
    grid: { gap: "md", min: "card" },
    panes: { gap: "xl", min: "card-wide" },
    strip: { gap: "md", min: "tile" },
    center: { gap: "none" },
  } as const satisfies Record<Pattern, Options>;
</script>

<script lang="ts">
  import type { Snippet } from "svelte";
  import type { HTMLAttributes } from "svelte/elements";
  import { cn } from "@/ui/cn";

  /**
   * Arrange children: `stack` (vertical rhythm), `cluster` (wrapping row), `split` (spread
   * apart, such as a title and its actions), `grid` (responsive columns at least `min` wide,
   * where `tile-pair` keeps two on narrow screens, or exactly `columns`), `panes` (a fixed set
   * of regions sharing the row, each at least `min` wide, stacking when they don't fit), `strip` (one
   * row of equal columns, `tile` or `card` wide, that scrolls sideways when they don't fit), or
   * `center`. Each
   * pattern has defaults that the other options replace. Use `as="ul"` for a list of cards so
   * each child is an `li`.
   */
  type Props = HTMLAttributes<HTMLElement> &
    Options & {
      pattern?: Pattern;
      as?: "div" | "section" | "article" | "header" | "footer" | "nav" | "ul" | "ol" | "li";
      children?: Snippet;
    };
  let {
    as = "div",
    pattern = "stack",
    gap,
    rowGap,
    min,
    columns,
    align,
    justify,
    wrap = true,
    class: className,
    children,
    ...rest
  }: Props = $props();
  const defaults: Options = $derived(PATTERN_DEFAULTS[pattern]);
</script>

<svelte:element
  this={as}
  class={cn(
    layoutStyles({
      pattern,
      gap: gap ?? defaults.gap ?? "none",
      rowGap: rowGap ?? "none",
      min: pattern === "grid" && columns === undefined ? (min ?? defaults.min) : "none",
      paneMin: pattern === "panes" ? (min ?? defaults.min) : "none",
      stripMin: pattern === "strip" ? ((min ?? defaults.min) === "card" ? "card" : "tile") : "none",
      columns: pattern === "grid" ? (columns ?? "none") : "none",
      align: align ?? defaults.align ?? "none",
      justify: justify ?? defaults.justify ?? "none",
      wrap: pattern === "cluster" || pattern === "split" ? wrap : "none",
      list: as === "ul" || as === "ol",
    }),
    className,
  )}
  {...rest}
>
  {@render children?.()}
</svelte:element>
