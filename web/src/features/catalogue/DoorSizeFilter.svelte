<script lang="ts">
  import { isEqual } from "es-toolkit";
  import type { DoorSizeCount } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { openingShapeLabel } from "@/locales/vocabulary.gen";
  import Heading from "@/ui/content/Heading.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import Chip from "@/ui/feedback/Chip.svelte";
  import ChoiceGroup from "@/ui/forms/ChoiceGroup.svelte";
  import RangeField from "@/ui/forms/RangeField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import FilterPanel from "@/ui/patterns/FilterPanel.svelte";
  import {
    ANY_DOOR_SIZE,
    commonDoorSizes,
    doorSizeChoices,
    doorSizeLabel,
    isAnyDoorSize,
    OPENING_SHAPES,
    type DoorSize,
  } from "./door-size";

  /**
   * Narrows a listing to door openings: the most common sizes one click away, then a panel
   * listing every size, with a form for ranges, depth and shape. Everything is a link or
   * a GET form, so it works without JavaScript.
   */
  type Props = {
    size: DoorSize;
    /** Openings in the listing whatever the size filter, as the API counts them. */
    counts: DoorSizeCount[];
    /** The listing narrowed to another size. */
    href: (size: DoorSize) => string;
    /** Where the panel's form goes; it owns the `DoorSize` fields. */
    form: { action: string; hidden: [string, string][]; resetHref: string };
  };
  let { size, counts, href, form }: Props = $props();
  const id = $props.id();

  const choices = $derived(doorSizeChoices(counts));
  const common = $derived(commonDoorSizes(choices));
  const isCommon = $derived(
    isAnyDoorSize(size) || common.some((choice) => isEqual(choice.size, size)),
  );
  const picks = $derived([
    { label: m.doorSizeAny(), href: href(ANY_DOOR_SIZE), current: isAnyDoorSize(size) },
    ...common.map((choice) => ({
      label: choice.label,
      href: href(choice.size),
      current: isEqual(choice.size, size),
    })),
    // Any other size still shows as the current one.
    ...(isCommon ? [] : [{ label: doorSizeLabel(size), href: href(size), current: true }]),
  ]);
  const text = (bound: number | null) => (bound === null ? "" : String(bound));
  const axes = $derived([
    {
      label: m.doorSizeWidth(),
      min: { name: "min_width", value: text(size.min_width), label: m.doorSizeMinWidth() },
      max: { name: "max_width", value: text(size.max_width), label: m.doorSizeMaxWidth() },
    },
    {
      label: m.doorSizeHeight(),
      min: { name: "min_height", value: text(size.min_height), label: m.doorSizeMinHeight() },
      max: { name: "max_height", value: text(size.max_height), label: m.doorSizeMaxHeight() },
    },
    {
      label: m.doorSizeDepth(),
      min: { name: "min_depth", value: text(size.min_depth), label: m.doorSizeMinDepth() },
      max: { name: "max_depth", value: text(size.max_depth), label: m.doorSizeMaxDepth() },
    },
  ]);
  const shapes = [
    { value: "", label: m.doorSizeAnyShape() },
    ...OPENING_SHAPES.map((shape) => ({ value: shape, label: openingShapeLabel(shape) })),
  ];
</script>

<Layout pattern="stack" gap="sm">
  <SegmentedControl label={m.doorSizeLabel()} items={picks} />
  <Disclosure summary={m.doorSizeMore()} open={!isCommon}>
    <Layout pattern="stack" gap="lg">
      {#if choices.length > 0}
        <Layout as="nav" pattern="stack" gap="sm" aria-labelledby={`${id}-all`}>
          <Heading level={2} id={`${id}-all`}>{m.doorSizeAll()}</Heading>
          <Layout pattern="cluster" gap="xs">
            {#each choices as choice (choice.label)}
              <Chip
                href={href(choice.size)}
                tone={isEqual(choice.size, size) ? "accent" : "neutral"}
                >{m.doorSizeChoice({ size: choice.label, count: choice.categories })}</Chip
              >
            {/each}
          </Layout>
        </Layout>
      {/if}
      <FilterPanel
        action={form.action}
        hidden={form.hidden}
        resetHref={form.resetHref}
        title={m.doorSizeCustom()}
        applyLabel={m.doorSizeApply()}
        resetLabel={m.doorSizeReset()}
      >
        <Text size="sm" tone="muted">{m.doorSizeOpenEnded()}</Text>
        <Layout pattern="cluster" gap="lg" align="start">
          {#each axes as axis (axis.label)}
            <RangeField
              label={axis.label}
              separator={m.doorSizeTo()}
              unit={m.doorSizeBlocks()}
              min={axis.min}
              max={axis.max}
            />
          {/each}
        </Layout>
        <ChoiceGroup
          label={m.doorSizeShape()}
          name="shape"
          variant="inline"
          options={shapes}
          value={size.shape ?? ""}
        />
      </FilterPanel>
    </Layout>
  </Disclosure>
</Layout>
