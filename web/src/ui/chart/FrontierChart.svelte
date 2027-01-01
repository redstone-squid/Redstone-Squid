<script lang="ts">
  import { scaleSymlog } from "d3-scale";
  import { Axis, ChartCore, Grid, Svg } from "layerchart";
  import { IsMounted } from "runed";
  import { cn } from "@/ui/cn";
  import Chart from "./Chart.svelte";
  import PlotFocus from "./PlotFocus.svelte";
  import { axisClasses } from "./styles";
  import type { ChartAxis, ChartTable, FrontierMark } from "./types";

  /**
   * A frontier where lower values are better on both axes, drawn as a staircase: from each point the
   * best `y` holds until the next point's `x`, then drops. Pass `marks` in frontier order.
   * Both axes are logarithmic, since a frontier's sizes and times often span orders of
   * magnitude; zero is still drawn.
   *
   * A point with a `tiebreak` keeps the previous point's `y`, so it sits on a flat stretch of
   * the line, which shows the tie; it is captioned with its tiebreak when there is room. A point
   * with an unknown coordinate sits in a lane past that axis, labelled `labels.unknown`, and the
   * steps reaching it are dashed.
   *
   * `others` are results behind the frontier, drawn as small dots under it. Those outside the
   * axes, which only the frontier or `domain` sets, are left out. The pointer reaches them but
   * the arrow keys do not.
   *
   * Points with `href` are links. With `interactive`, the hydrated plot shows a point's
   * details under the pointer, a tap picks the nearest point, and the plot takes focus: arrow
   * keys step along the frontier, Home and End jump to either end, and Enter follows the link.
   */
  type Props = {
    title: string;
    description: string;
    marks: FrontierMark[];
    others?: FrontierMark[];
    /** Ticks fall on 1, 2, 3 or 5 of a power of ten times `tickUnit`, such as 20 for seconds. */
    x: ChartAxis<number> & { tickUnit?: number };
    /**
     * With `rate`, a `y` is shown as `rate / y`, such as ticks per block as blocks per second.
     * Higher rates then sit higher, and the ticks fall on round ones.
     */
    y: ChartAxis<number> & { tickUnit?: number; rate?: number };
    table?: ChartTable;
    height?: "sm" | "md" | "lg";
    interactive?: boolean;
    labels: { showData: string; unknown: string };
    class?: string;
  };
  let {
    title,
    description,
    marks,
    others = [],
    x,
    y,
    table,
    height = "lg",
    interactive = false,
    labels,
    class: className,
  }: Props = $props();

  const formatX = (value: number) => x.format?.(value) ?? String(value);
  const formatY = (value: number) => y.format?.(value) ?? String(value);

  // Unknown lanes sit past the axes, apart from the scale so they never read as a value.
  const X_LANE = { gap: 16, band: 48 };
  const Y_LANE = { gap: 10, band: 24 };
  const hasXLane = $derived(marks.some((mark) => mark.x === null));
  const hasYLane = $derived(marks.some((mark) => mark.y === null));
  const padding = $derived({
    top: 28 + (hasYLane ? Y_LANE.gap + Y_LANE.band : 0),
    right: 12 + (hasXLane ? X_LANE.gap + X_LANE.band : 0),
    bottom: 44,
    left: hasYLane ? 60 : 48,
  });

  const knownX = $derived(marks.flatMap((mark) => (mark.x === null ? [] : [mark.x])));
  const knownY = $derived(marks.flatMap((mark) => (mark.y === null ? [] : [mark.y])));
  // Symlog rather than log so a zero, such as an instant door, still has a place. The domain
  // hugs the data instead of starting at zero, which would waste the decades below the
  // smallest point; past the last size there is room for its step's tail.
  const around = (values: number[], below: number, above: number): [number, number] =>
    values.length === 0 ? [1, 10] : [Math.min(...values) / below, Math.max(1, ...values) * above];
  const xDomain = $derived(x.domain ?? around(knownX, 1.15, 1.3));
  const yDomain = $derived(y.domain ?? around(knownY, 1.3, 1.3));

  /**
   * Log ticks in `unit`s, from the densest steps per power of ten whose neighbours stay `gap`
   * pixels apart over an axis `length` pixels long, and zero when the domain holds it.
   */
  function logTicks(
    [low, high]: [number, number],
    unit: number,
    length: number,
    gap: number,
    least = 1,
  ): number[] {
    const perRatio = length / Math.log(high / Math.max(low, unit));
    const tiers = [[1, 1.5, 2, 3, 4, 5, 7], [1, 2, 3, 5], [1, 2, 5], [1, 3], [1]];
    const steps = tiers.find((tier) => {
      const closest = Math.min(...tier.map((step, i) => (tier[i + 1] ?? 10) / step));
      return Math.log(closest) * perRatio >= gap;
    }) ?? [1];
    const ticks = low <= 0 ? [0] : [];
    for (let power = Math.floor(Math.log10(Math.max(least, low) / unit)); ; power++) {
      // Rounded so 0.1 × 3 × 20 lands on 6 and not 6.000000000000001.
      const values = steps.map((step) => Number((step * 10 ** power * unit).toPrecision(12)));
      if (values[0] === undefined || values[0] > high) break;
      ticks.push(...values.filter((value) => value >= low && value <= high));
    }
    return ticks;
  }

  function yAxisTicks(length: number): number[] {
    const { rate } = y;
    if (rate === undefined) return logTicks(yDomain, y.tickUnit ?? 1, length, 28);
    const [low, high] = yDomain;
    return logTicks([rate / high, rate / low], 0.01, length, 28, 0.01).map((v) => rate / v);
  }

  // The caption may not fit on the plot, so the tiebreak is always in the spoken name.
  const describe = (mark: FrontierMark) =>
    [
      mark.label,
      mark.tiebreak,
      ...mark.details.map((detail) => `${detail.label} ${[detail.value].flat().join(", ")}`),
    ]
      .filter((part) => part !== undefined)
      .join(", ");

  const within = (value: number | null, [low, high]: [number, number]) =>
    value !== null && value >= low && value <= high;
  // The frontier's points come first, so the arrow keys stay among them.
  const reachable = $derived([
    ...marks,
    ...others.filter((mark) => within(mark.x, xDomain) && within(mark.y, yDomain)),
  ]);

  let active = $state<number>();
  const mounted = new IsMounted();
  const activeMark = $derived(active === undefined ? undefined : reachable[active]);
</script>

<Chart
  measurePlot
  {title}
  {description}
  {table}
  {height}
  group={interactive || marks.some((mark) => mark.href !== undefined)}
  {labels}
  class={className}
>
  {#snippet plot({ width, height: plotHeight })}
    {#if interactive && mounted.current}
      <PlotFocus
        label={title}
        value={active}
        max={marks.length - 1}
        vertical
        href={activeMark?.href}
        onmove={(index) => (active = index)}
        onclear={() => (active = undefined)}
      >
        {#if activeMark !== undefined}{describe(activeMark)}{/if}
      </PlotFocus>
    {/if}
    <ChartCore
      ssr
      {width}
      height={plotHeight}
      data={marks}
      xScale={scaleSymlog()}
      yScale={scaleSymlog()}
      {xDomain}
      yDomain={y.rate === undefined ? yDomain : yDomain.toReversed()}
      {padding}
      tooltipContext={false}
      class="w-full!"
    >
      {#snippet children({ context })}
        {@const xLane = context.width + X_LANE.gap + X_LANE.band / 2}
        {@const yLane = -Y_LANE.gap - Y_LANE.band / 2}
        {@const px = (mark: FrontierMark) =>
          mark.x === null ? xLane : (context.xScale(mark.x) as number)}
        {@const py = (mark: FrontierMark) =>
          mark.y === null ? yLane : (context.yScale(mark.y) as number)}
        {@const unknown = (mark: FrontierMark) => mark.x === null || mark.y === null}
        {@const last = marks.at(-1)}
        {@const yTicks = yAxisTicks(context.height)}
        {@const nearest = (event: PointerEvent | MouseEvent) => {
          const svg = (event.currentTarget as SVGElement).ownerSVGElement;
          const box = svg?.getBoundingClientRect();
          if (box === undefined || box.width === 0) return undefined;
          const scale = width / box.width;
          const pointerX = (event.clientX - box.left) * scale - context.padding.left;
          const pointerY = (event.clientY - box.top) * scale - context.padding.top;
          const distances = reachable.map((mark) =>
            Math.hypot(px(mark) - pointerX, py(mark) - pointerY),
          );
          return distances.indexOf(Math.min(...distances));
        }}
        <Svg viewBox={`0 0 ${width} ${plotHeight}`} class="size-full overflow-visible">
          <Grid y {yTicks} classes={{ line: "stroke-line" }} />
          <Axis
            placement="left"
            ticks={yTicks}
            format={formatY}
            label={y.label}
            labelPlacement="start"
            classes={axisClasses}
          />
          <Axis
            placement="bottom"
            ticks={logTicks(xDomain, x.tickUnit ?? 1, context.width, 56)}
            format={formatX}
            label={x.label}
            rule
            tickOcclusion
            classes={axisClasses}
          />
          {#if hasYLane}
            <rect
              x={0}
              y={-Y_LANE.gap - Y_LANE.band}
              width={context.width + (hasXLane ? X_LANE.gap + X_LANE.band : 0)}
              height={Y_LANE.band}
              rx={4}
              class="fill-surface-muted"
            />
            <text x={-8} y={yLane} dy="0.32em" text-anchor="end" class="fill-fg-muted text-xs"
              >{labels.unknown}</text
            >
          {/if}
          {#if hasXLane}
            <rect
              x={context.width + X_LANE.gap}
              y={hasYLane ? -Y_LANE.gap - Y_LANE.band : 0}
              width={X_LANE.band}
              height={context.height + (hasYLane ? Y_LANE.gap + Y_LANE.band : 0)}
              rx={4}
              class="fill-surface-muted"
            />
            <text
              x={xLane}
              y={context.height + 16}
              dy="0.32em"
              text-anchor="middle"
              class="fill-fg-muted text-xs">{labels.unknown}</text
            >
          {/if}
          {#if activeMark !== undefined}
            <!-- Guides read the active point off both axes. -->
            <g class="stroke-line-strong" stroke-dasharray="3 3">
              {#if activeMark.y !== null}
                <line x1={0} x2={px(activeMark)} y1={py(activeMark)} y2={py(activeMark)} />
              {/if}
              {#if activeMark.x !== null}
                <line
                  x1={px(activeMark)}
                  x2={px(activeMark)}
                  y1={py(activeMark)}
                  y2={context.height}
                />
              {/if}
            </g>
          {/if}
          <!-- The pointer picks the nearest point anywhere on the plot, lanes included. -->
          <g
            role="presentation"
            onpointermove={(event) => {
              if (interactive) active = nearest(event);
            }}
            onpointerleave={() => (active = undefined)}
          >
            {#if interactive && mounted.current}
              <rect
                role="presentation"
                x={-context.padding.left}
                y={-context.padding.top}
                {width}
                height={plotHeight}
                class="fill-transparent"
                onclick={(event) => (active = nearest(event))}
              />
            {/if}
            {#each reachable.slice(marks.length) as mark, index (mark.id)}
              {@const isActive = active === marks.length + index}
              {#snippet dot()}
                <!-- The transparent stroke makes the small dot easier to press. -->
                <circle
                  cx={px(mark)}
                  cy={py(mark)}
                  r={isActive ? 5 : 3}
                  class={isActive
                    ? "fill-fg-muted stroke-transparent"
                    : "fill-line-strong stroke-transparent"}
                  stroke-width="10"
                  pointer-events="all"
                />
              {/snippet}
              {#if mark.href !== undefined}
                <a href={mark.href} tabindex="-1" aria-label={describe(mark)}>{@render dot()}</a>
              {:else}
                {@render dot()}
              {/if}
            {/each}
            {#each marks.slice(1) as mark, index (mark.id)}
              {@const previous = marks[index]}
              {#if previous !== undefined}
                <path
                  d={`M${px(previous)},${py(previous)}H${px(mark)}V${py(mark)}`}
                  class="fill-none stroke-accent"
                  stroke-width="2"
                  stroke-linejoin="round"
                  stroke-dasharray={unknown(previous) || unknown(mark) ? "4 4" : undefined}
                />
              {/if}
            {/each}
            {#if last !== undefined && last.x !== null}
              <!-- Past the last size, its time is still the best there is. -->
              <path
                d={`M${px(last)},${py(last)}H${context.width}`}
                class="fill-none stroke-accent"
                stroke-width="2"
                stroke-dasharray={last.y === null ? "4 4" : undefined}
              />
            {/if}
            {#each marks as mark, index (mark.id)}
              {@const isActive = active === index}
              {@const caption = mark.tiebreak}
              {@const room = Math.min(
                ...[marks[index - 1], marks[index + 1]].map((neighbour) =>
                  neighbour === undefined ? Infinity : Math.abs(px(neighbour) - px(mark)),
                ),
              )}
              {#snippet marker()}
                <circle
                  cx={px(mark)}
                  cy={py(mark)}
                  r={isActive ? 7 : 5}
                  class="fill-accent stroke-surface"
                  stroke-width="2"
                />
              {/snippet}
              {#if mark.href !== undefined}
                <a href={mark.href} aria-label={describe(mark)}>{@render marker()}</a>
              {:else}
                {@render marker()}
              {/if}
              <!-- A rough width for xs text: caption only when the neighbours leave room. -->
              <!-- Above the step at the bottom of the plot, so it clears the axis. -->
              {#if caption !== undefined && room > caption.length * 3.5 + 12}
                <text
                  x={px(mark)}
                  y={py(mark) + (py(mark) > context.height - 30 ? -18 : 18)}
                  dy="0.32em"
                  text-anchor="middle"
                  class="pointer-events-none fill-fg-muted text-xs">{caption}</text
                >
              {/if}
            {/each}
          </g>
        </Svg>
        {#if interactive && mounted.current && activeMark !== undefined}
          {@const left = px(activeMark) + context.padding.left}
          {@const top = py(activeMark) + context.padding.top}
          <!-- eslint-disable svelte/no-inline-styles -- the tooltip follows the active point -->
          <div
            class={cn(
              "pointer-events-none absolute z-dropdown grid w-max max-w-72 gap-1 rounded-sm border border-line bg-surface-raised px-3 py-2 text-xs whitespace-nowrap shadow-overlay",
              left > width * 0.6 ? "-ms-3 -translate-x-full" : "ms-3",
              top > plotHeight / 2 ? "-mt-2 -translate-y-full" : "mt-2",
            )}
            style:left={`${left}px`}
            style:top={`${top}px`}
            aria-hidden="true"
          >
            <!-- eslint-enable svelte/no-inline-styles -->
            <p class="font-semibold">{activeMark.label}</p>
            {#each activeMark.details as detail (detail.label)}
              <p class="flex items-start justify-between gap-4">
                <span class={detail.changed === true ? "text-fg" : "text-fg-muted"}
                  >{detail.label}</span
                >
                <span
                  class={cn(
                    "grid justify-items-end tabular-nums",
                    detail.changed === true && "font-semibold",
                  )}
                >
                  {#each [detail.value].flat() as line, index (index)}<span>{line}</span>{/each}
                </span>
              </p>
            {/each}
          </div>
        {/if}
      {/snippet}
    </ChartCore>
  {/snippet}
</Chart>
