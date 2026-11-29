<script lang="ts">
  import { onMount, tick, type Snippet } from "svelte";
  import RangeField from "./RangeField.svelte";

  type Bound = { name: string; value: string; label: string };
  type Axis = { label: string; min: Bound; max: Bound };
  /** Whole numbers from `min` to `max`; a null `max` has no limit. */
  type Span = { min: number; max: number | null };
  /** Like `Span`, but a range typed into the fields may leave either end open. */
  type Bounds = { min: number | null; max: number | null };

  /**
   * Picks a range over two whole-number axes, such as door width and height, from a grid of
   * counts. Each cell is shaded by its count and links to its exact pair through `href`; past
   * `limit`, values share one last column or row. Beside the grid, a
   * `RangeField` per axis holds the bounds as form fields, followed by `children`.
   *
   * Bind `x` and `y`: once hydrated, picking a cell or dragging across cells with a mouse or
   * pen writes their bounds and submits the enclosing form, and Shift-click stretches the
   * current range to the cell. Without JavaScript the links and fields still work. Touch keeps
   * scrolling the page, so touch users tap cells or type bounds.
   */
  type Props = {
    label: string;
    x: Axis;
    y: Axis;
    cells: { x: number; y: number; count: number }[];
    href: (x: Span, y: Span) => string;
    separator: string;
    unit?: string;
    limit?: number;
    /** Marks cells where both values are equal, such as square openings. */
    diagonal?: boolean;
    labels: {
      /** Names the last column or row from its smallest value, such as "21+". */
      overflow: (min: number) => string;
      cell: (x: string, y: string, count: number) => string;
      /** Describes the range being dragged or in the fields, with the count inside it. */
      selection: (x: Bounds, y: Bounds, count: number) => string;
      /** Shown under the grid once hydrated, while nothing is hovered or chosen. */
      gesture: string;
    };
    children?: Snippet;
  };
  let {
    label,
    x = $bindable(),
    y = $bindable(),
    cells,
    href,
    separator,
    unit,
    limit = 20,
    diagonal = false,
    labels,
    children,
  }: Props = $props();
  const id = $props.id();

  // Values past `limit` fall into bucket `limit + 1`.
  const bucket = (value: number) => Math.min(value, limit + 1);
  const span = (b: number): Span =>
    b > limit ? { min: limit + 1, max: null } : { min: b, max: b };
  const name = (b: number) => (b > limit ? labels.overflow(limit + 1) : String(b));

  const counts = $derived.by(() => {
    // eslint-disable-next-line svelte/prefer-svelte-reactivity -- rebuilt whole by $derived
    const totals = new Map<string, number>();
    for (const cell of cells) {
      const key = `${bucket(cell.x)},${bucket(cell.y)}`;
      totals.set(key, (totals.get(key) ?? 0) + cell.count);
    }
    return totals;
  });
  const columns = $derived(bucket(Math.max(1, ...cells.map((cell) => cell.x))));
  const rows = $derived(bucket(Math.max(1, ...cells.map((cell) => cell.y))));
  // Counts span three orders of magnitude, so shade by log to keep rare pairs visible.
  const peak = $derived(Math.log1p(Math.max(1, ...counts.values())));
  const shade = (count: number) => (0.15 + (0.85 * Math.log1p(count)) / peak).toFixed(3);
  const tickLabel = (b: number) => (b > limit || b === 1 || b % 5 === 0 ? name(b) : "");

  const read = (value: string) => (/^\d+$/.test(value) ? Number(value) : null);
  type Rect = { x0: number; x1: number; y0: number; y1: number };
  const drawn = (bound: Bound, fallback: number) => {
    const value = read(bound.value);
    return value === null ? fallback : bucket(value);
  };
  // The range in the fields, in buckets; null when every field is empty.
  const chosen = $derived<Rect | null>(
    [x.min, x.max, y.min, y.max].every((bound) => bound.value.trim() === "")
      ? null
      : {
          x0: drawn(x.min, 1),
          x1: drawn(x.max, columns),
          y0: drawn(y.min, 1),
          y1: drawn(y.max, rows),
        },
  );

  let root: HTMLElement | undefined = $state();
  let hydrated = $state(false);
  let drag = $state<{ from: [number, number]; to: [number, number]; moved: boolean } | null>(null);
  let active = $state<string | null>(null);
  // Set when a pointer press already chose, so the click that follows does not follow the link.
  let pressed = false;
  onMount(() => {
    hydrated = true;
  });

  const inBounds = (value: number, bounds: Bounds) =>
    (bounds.min === null || value >= bounds.min) && (bounds.max === null || value <= bounds.max);
  const summarize = (bx: Bounds, by: Bounds) =>
    labels.selection(
      bx,
      by,
      cells
        .filter((cell) => inBounds(cell.x, bx) && inBounds(cell.y, by))
        .reduce((sum, cell) => sum + cell.count, 0),
    );
  // A drag describes its range, then the hovered cell, then the range in the fields.
  const readout = $derived.by(() => {
    if (drag?.moved === true && shown !== null) {
      const bounds = (low: number, high: number) => ({ min: span(low).min, max: span(high).max });
      return summarize(bounds(shown.x0, shown.x1), bounds(shown.y0, shown.y1));
    }
    if (active !== null) return active;
    if (chosen !== null) {
      const bounds = (axis: Axis) => ({ min: read(axis.min.value), max: read(axis.max.value) });
      return summarize(bounds(x), bounds(y));
    }
    return labels.gesture;
  });

  const between = (a: number, b: number): [number, number] => [Math.min(a, b), Math.max(a, b)];
  const shown = $derived.by<Rect | null>(() => {
    if (drag === null) return chosen;
    const [x0, x1] = between(drag.from[0], drag.to[0]);
    const [y0, y1] = between(drag.from[1], drag.to[1]);
    return { x0, x1, y0, y1 };
  });
  const inside = (cx: number, cy: number) =>
    shown !== null && cx >= shown.x0 && cx <= shown.x1 && cy >= shown.y0 && cy <= shown.y1;

  async function choose(rect: Rect) {
    const write = (axis: Axis, low: number, high: number) => {
      axis.min.value = String(span(low).min);
      axis.max.value = String(span(high).max ?? "");
    };
    write(x, rect.x0, rect.x1);
    write(y, rect.y0, rect.y1);
    await tick();
    root?.closest("form")?.requestSubmit();
  }

  let heat: HTMLElement | undefined = $state();
  /**
   * The cell under the pointer, found from its position so the gaps between cells count too.
   * With `clamp`, a pointer outside the cells takes the nearest edge cell, so a drag can
   * overshoot the grid.
   */
  function cellAt(event: PointerEvent, clamp: boolean): [number, number] | null {
    const corner = (cx: number, cy: number) =>
      heat
        ?.querySelector(`[data-x="${String(cx)}"][data-y="${String(cy)}"]`)
        ?.getBoundingClientRect();
    const [topLeft, bottomRight] = [corner(1, rows), corner(columns, 1)];
    if (topLeft === undefined || bottomRight === undefined) return null;
    const fx = (event.clientX - topLeft.left) / (bottomRight.right - topLeft.left);
    const fy = (bottomRight.bottom - event.clientY) / (bottomRight.bottom - topLeft.top);
    if (!clamp && (fx < 0 || fx >= 1 || fy < 0 || fy >= 1)) return null;
    const pick = (fraction: number, count: number) =>
      Math.min(count, Math.max(1, Math.floor(fraction * count) + 1));
    return [pick(fx, columns), pick(fy, rows)];
  }

  function onpointerdown(event: PointerEvent & { currentTarget: HTMLElement }) {
    if (event.pointerType === "touch" || event.button !== 0 || event.shiftKey) return;
    const at = cellAt(event, false);
    if (at === null) return;
    // Keeps the browser from dragging the link or selecting text.
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    drag = { from: at, to: at, moved: false };
  }
  function onpointermove(event: PointerEvent) {
    const at = cellAt(event, drag !== null);
    if (at !== null) active = describe(...at);
    if (drag === null || at === null) return;
    if (at[0] !== drag.to[0] || at[1] !== drag.to[1]) drag = { ...drag, to: at, moved: true };
  }
  function onpointerup() {
    if (drag === null) return;
    const [x0, x1] = between(drag.from[0], drag.to[0]);
    const [y0, y1] = between(drag.from[1], drag.to[1]);
    drag = null;
    pressed = true;
    void choose({ x0, x1, y0, y1 });
  }
  // Keyboard activation and touch taps arrive as a click alone.
  function onclick(event: MouseEvent) {
    // A drag released over a gap clicks the grid itself, so clear this before looking for a cell.
    if (pressed) {
      pressed = false;
      event.preventDefault();
      return;
    }
    const cell = event.target instanceof HTMLElement ? event.target.closest("[data-cell]") : null;
    if (!(cell instanceof HTMLElement)) return;
    event.preventDefault();
    const [cx, cy] = [Number(cell.dataset.x), Number(cell.dataset.y)];
    const around = event.shiftKey && chosen !== null ? chosen : { x0: cx, x1: cx, y0: cy, y1: cy };
    void choose({
      x0: Math.min(around.x0, cx),
      x1: Math.max(around.x1, cx),
      y0: Math.min(around.y0, cy),
      y1: Math.max(around.y1, cy),
    });
  }
  function onfocusin(event: FocusEvent) {
    const cell = event.target instanceof HTMLElement ? event.target.dataset : null;
    if (cell?.x !== undefined) active = describe(Number(cell.x), Number(cell.y));
  }

  const describe = (cx: number, cy: number) =>
    labels.cell(name(cx), name(cy), counts.get(`${cx},${cy}`) ?? 0);
  const range = (from: number, to: number, step: number) =>
    Array.from({ length: Math.abs(to - from) + 1 }, (_, index) => from + index * step);
</script>

<div bind:this={root} class="@container min-w-0">
  <div class="grid min-w-0 gap-x-8 gap-y-5 @2xl:grid-cols-[minmax(0,1fr)_minmax(0,auto)]">
    <div role="group" aria-labelledby={`${id}-label`} class="grid min-w-0 content-start gap-2">
      <div id={`${id}-label`} class="font-semibold">{label}</div>
      <div data-plot class="grid gap-2">
        <div class="text-xs text-fg-muted" aria-hidden="true">{y.label}</div>
        <!-- eslint-disable svelte/no-inline-styles -- the column count and shades are data -->
        <!-- Clicks come from the cell links, which handle their own keys. -->
        <!-- svelte-ignore a11y_no_static_element_interactions, a11y_click_events_have_key_events -->
        <div
          bind:this={heat}
          data-heat
          style:--columns={columns}
          onpointerdown={hydrated ? onpointerdown : undefined}
          onpointermove={hydrated ? onpointermove : undefined}
          onpointerup={hydrated ? onpointerup : undefined}
          onpointercancel={() => (drag = null)}
          onpointerleave={() => (active = null)}
          onclick={hydrated ? onclick : undefined}
          {onfocusin}
        >
          {#each range(rows, 1, -1) as cy (cy)}
            <span data-tick aria-hidden="true">{tickLabel(cy)}</span>
            {#each range(1, columns, 1) as cx (cx)}
              {@const count = counts.get(`${cx},${cy}`) ?? 0}
              {#if count > 0}
                <a
                  data-cell
                  data-x={cx}
                  data-y={cy}
                  data-chosen={inside(cx, cy) || undefined}
                  data-dimmed={(shown !== null && !inside(cx, cy)) || undefined}
                  data-diagonal={(diagonal && cx === cy && cx <= limit) || undefined}
                  style:--shade={shade(count)}
                  draggable="false"
                  href={href(span(cx), span(cy))}
                  aria-label={describe(cx, cy)}
                ></a>
              {:else}
                <span
                  data-cell
                  data-empty
                  data-x={cx}
                  data-y={cy}
                  data-chosen={inside(cx, cy) || undefined}
                  data-diagonal={(diagonal && cx === cy && cx <= limit) || undefined}
                ></span>
              {/if}
            {/each}
          {/each}
          <span></span>
          {#each range(1, columns, 1) as cx (cx)}
            <span data-tick aria-hidden="true">{tickLabel(cx)}</span>
          {/each}
        </div>
        <!-- eslint-enable svelte/no-inline-styles -->
        <div class="text-end text-xs text-fg-muted" aria-hidden="true">{x.label}</div>
      </div>
      {#if hydrated}
        <p class="text-sm text-fg-muted tabular-nums" aria-hidden="true">
          {readout}
        </p>
      {/if}
    </div>
    <div class="grid min-w-0 content-start gap-4">
      <RangeField label={x.label} {separator} {unit} bind:min={x.min} bind:max={x.max} />
      <RangeField label={y.label} {separator} {unit} bind:min={y.min} bind:max={y.max} />
      {@render children?.()}
    </div>
  </div>
</div>

<style>
  [data-heat] {
    display: grid;
    grid-template-columns: auto repeat(var(--columns), minmax(0, 1fr));
    gap: 2px;
    user-select: none;
  }
  /* The axis labels line up with the grid's edges, so they share its width. */
  [data-plot] {
    max-inline-size: 30rem;
  }
  [data-tick] {
    display: grid;
    place-items: center;
    min-inline-size: 1.5em;
    font-size: var(--text-xs);
    color: var(--color-fg-muted);
    font-variant-numeric: tabular-nums;
  }
  [data-cell] {
    position: relative;
    aspect-ratio: 1;
    border-radius: 2px;
    background: var(--color-surface-muted);
  }
  a[data-cell] {
    background: color-mix(
      in oklch,
      var(--color-accent) calc(var(--shade) * 100%),
      var(--color-surface-muted)
    );
    cursor: crosshair;
  }
  a[data-cell]:hover {
    outline: 2px solid var(--color-fg-muted);
  }
  [data-cell][data-diagonal]::after {
    position: absolute;
    inset: 0;
    border-radius: inherit;
    box-shadow: inset 0 0 0 1px var(--color-line-strong);
    content: "";
  }
  [data-cell][data-dimmed] {
    opacity: 0.35;
  }
  [data-cell][data-chosen] {
    outline: 2px solid var(--color-fg);
  }
  a[data-cell]:focus-visible {
    outline: 3px solid var(--color-focus);
    outline-offset: 1px;
  }
</style>
