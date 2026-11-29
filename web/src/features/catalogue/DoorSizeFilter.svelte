<script lang="ts">
  import { isEqual } from "es-toolkit";
  import type { DoorSizeCount } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { openingShapeLabel } from "@/locales/vocabulary.gen";
  import Text from "@/ui/content/Text.svelte";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import GridRangeField from "@/ui/forms/GridRangeField.svelte";
  import RangeField from "@/ui/forms/RangeField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import FilterPanel from "@/ui/patterns/FilterPanel.svelte";
  import {
    ANY_DOOR_SIZE,
    commonDoorSizes,
    DOOR_SIZE_FIELDS,
    doorOpenings,
    doorSizeLabel,
    isAnyDoorSize,
    OPENING_SHAPES,
    type DoorSize,
  } from "./door-size";
  import { RouteNavigation } from "@/navigation/route";

  /**
   * Narrows a door listing on the current page to openings: the most common sizes one click
   * away, then a panel with every opening on a width by height grid and fields for ranges,
   * depth and shape. The picks are links and the panel is a GET form, so it works without
   * JavaScript; hydrated, dragging across the grid picks a range. Without `counts` there is
   * nothing to pick from or grid, so only the fields show.
   */
  type Props = {
    url: URL;
    size: DoorSize;
    /** Openings in the listing whatever the size filter, as the API counts them. */
    counts: DoorSizeCount[];
  };
  type Params = { [K in keyof DoorSize]: NonNullable<DoorSize[K]> } & { page: number };
  let { url, size, counts }: Props = $props();

  const nav = $derived(new RouteNavigation<Params>(url));
  // Changing what is listed starts again from the first page.
  const href = (next: DoorSize) => nav.update({ ...next, page: null });
  const form = $derived(nav.form(DOOR_SIZE_FIELDS, { page: null }));

  const openings = $derived(doorOpenings(counts));
  const common = $derived(commonDoorSizes(openings));
  const isCommon = $derived(isAnyDoorSize(size) || common.some((choice) => isEqual(choice, size)));
  const picks = $derived([
    { label: m.doorSizeAny(), href: href(ANY_DOOR_SIZE), current: isAnyDoorSize(size) },
    ...common.map((choice) => ({
      label: doorSizeLabel(choice),
      href: href(choice),
      current: isEqual(choice, size),
    })),
    // Any other size still shows as the current one.
    ...(isCommon ? [] : [{ label: doorSizeLabel(size), href: href(size), current: true }]),
  ]);

  const text = (bound: number | null) => (bound === null ? "" : String(bound));
  // Seeded from the URL; the grid writes the bounds it picks before submitting the form.
  // svelte-ignore state_referenced_locally
  const fields = $state({
    width: {
      label: m.doorSizeWidth(),
      min: { name: "min_width", value: text(size.min_width), label: m.doorSizeMinWidth() },
      max: { name: "max_width", value: text(size.max_width), label: m.doorSizeMaxWidth() },
    },
    height: {
      label: m.doorSizeHeight(),
      min: { name: "min_height", value: text(size.min_height), label: m.doorSizeMinHeight() },
      max: { name: "max_height", value: text(size.max_height), label: m.doorSizeMaxHeight() },
    },
    depth: {
      min: { name: "min_depth", value: text(size.min_depth), label: m.doorSizeMinDepth() },
      max: { name: "max_depth", value: text(size.max_depth), label: m.doorSizeMaxDepth() },
    },
  });
  const cells = $derived(
    openings.map((opening) => ({ x: opening.width, y: opening.height, count: opening.categories })),
  );
  const shapes = [
    { value: "", label: m.doorSizeAnyShape() },
    ...OPENING_SHAPES.map((shape) => ({ value: shape, label: openingShapeLabel(shape) })),
  ];
</script>

{#snippet depthAndShape()}
  <RangeField
    label={m.doorSizeDepth()}
    separator={m.doorSizeTo()}
    unit={m.doorSizeBlocks()}
    bind:min={fields.depth.min}
    bind:max={fields.depth.max}
  />
  <ChoiceGroup
    label={m.doorSizeShape()}
    name="shape"
    variant="inline"
    options={shapes}
    value={size.shape ?? ""}
  />
{/snippet}

<Layout pattern="stack" gap="sm">
  {#if picks.length > 1}
    <SegmentedControl label={m.doorSizeLabel()} items={picks} />
  {/if}
  <Disclosure summary={m.doorSizeMore()} open={!isCommon}>
    <FilterPanel
      action={form.action}
      hidden={form.hidden}
      resetHref={form.resetHref}
      title={m.doorSizeAll()}
      applyLabel={m.doorSizeApply()}
      resetLabel={m.doorSizeReset()}
    >
      <Text size="sm" tone="muted">{m.doorSizeOpenEnded()}</Text>

      {#if cells.length > 0}
        <GridRangeField
          label={m.doorSizeGrid()}
          bind:x={fields.width}
          bind:y={fields.height}
          {cells}
          href={(x, y) =>
            href({
              ...ANY_DOOR_SIZE,
              min_width: x.min,
              max_width: x.max,
              min_height: y.min,
              max_height: y.max,
            })}
          separator={m.doorSizeTo()}
          unit={m.doorSizeBlocks()}
          diagonal
          labels={{
            overflow: (min) => m.doorSizeAtLeast({ min }),
            cell: (x, y, count) => m.doorSizeCell({ width: x, height: y, count }),
            selection: (x, y, count) =>
              m.doorSizeSelection({
                size: doorSizeLabel({
                  ...ANY_DOOR_SIZE,
                  min_width: x.min,
                  max_width: x.max,
                  min_height: y.min,
                  max_height: y.max,
                }),
                count,
              }),
            gesture: m.doorSizeGesture(),
          }}
        >
          {@render depthAndShape()}
        </GridRangeField>
      {:else}
        <RangeField
          label={fields.width.label}
          separator={m.doorSizeTo()}
          unit={m.doorSizeBlocks()}
          bind:min={fields.width.min}
          bind:max={fields.width.max}
        />
        <RangeField
          label={fields.height.label}
          separator={m.doorSizeTo()}
          unit={m.doorSizeBlocks()}
          bind:min={fields.height.min}
          bind:max={fields.height.max}
        />
        {@render depthAndShape()}
      {/if}
    </FilterPanel>
  </Disclosure>
</Layout>
