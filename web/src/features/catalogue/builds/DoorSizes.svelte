<script lang="ts">
  import type {
    ExpandableSummary,
    OpeningAxisRange,
    OpeningCheck,
    PublicBuildSummary,
  } from "@/generated/types.gen";
  import { timeUnit } from "@/locales/durations";
  import * as m from "@/locales/messages.gen";
  import { metricLabel, timing } from "@/features/catalogue/measurements";
  import { doorOpeningName } from "@/features/catalogue/filters/door-opening";
  import { buildRoute } from "@/navigation/builds";
  import Button from "@/ui/actions/Button.svelte";
  import Link from "@/ui/content/Link.svelte";
  import MetaList from "@/ui/content/MetaList.svelte";
  import Text from "@/ui/content/Text.svelte";
  import StatGroup from "@/ui/data/StatGroup.svelte";
  import TextField from "@/ui/forms/TextField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import { supportedSizes } from "./door-sizes";
  import { buildHref } from "./presentation";

  /**
   * The sizes an expandable door supports, and its volume and timings at one of them. The opening
   * comes from a GET form, so it stays in the address and works without JavaScript. Without
   * `check`, such as in a draft's preview, only the sizes show.
   */
  type Props = {
    build: Pick<PublicBuildSummary, "id" | "catalogue_name">;
    scaling: ExpandableSummary;
    check?: OpeningCheck;
  };
  let { build, scaling, check }: Props = $props();
  const form = $derived(buildRoute({ id: build.id }).form(["width", "height", "depth"], {}));
  const sizes = $derived(supportedSizes(scaling, build.catalogue_name.opening));
  const at = $derived(check?.at);
  const name = (opening: [number, number, number]) => doorOpeningName(...opening);

  const fixed = (side: OpeningAxisRange | null) =>
    side?.minimum != null && side.minimum === side.maximum;
  const fields = $derived.by(() => {
    if (check?.opening == null) return [];
    const [width, height, depth] = check.opening;
    return [
      { name: "width", label: m.draftExpansionWidth(), side: scaling.width, value: width },
      { name: "height", label: m.draftExpansionHeight(), side: scaling.height, value: height },
      // Nearly every door is one block deep, so depth is asked for only when it can differ.
      ...(depth !== 1 || (scaling.depth !== null && !fixed(scaling.depth))
        ? [{ name: "depth", label: m.draftExpansionDepth(), side: scaling.depth, value: depth }]
        : []),
    ];
  });
  const measured = $derived.by(() => {
    if (at?.supported !== true) return [];
    const timings = [
      { key: "opening_time", ticks: at.opening_time },
      { key: "closing_time", ticks: at.closing_time },
      { key: "visible_opening_time", ticks: at.visible_opening_time },
      { key: "visible_closing_time", ticks: at.visible_closing_time },
      { key: "opening_reset_time", ticks: at.opening_reset_time },
      { key: "closing_reset_time", ticks: at.closing_reset_time },
    ].flatMap(({ key, ticks }) => (ticks == null ? [] : [{ key, ticks }]));
    const unit = timeUnit(timings.map(({ ticks }) => ticks));
    return [
      ...(at.volume == null
        ? []
        : [{ label: m.catalogueVolume(), value: m.buildBlocks({ count: at.volume }) }]),
      ...timings.map(({ key, ticks }) => ({ label: metricLabel(key), value: timing(ticks, unit) })),
    ];
  });
</script>

<Layout pattern="stack" gap="sm" id="door-sizes">
  <Layout pattern="stack" gap="2xs">
    <Text weight="semibold">{m.doorSizes()}</Text>
    <MetaList items={sizes} />
  </Layout>
  {#if check?.opening != null}
    <form method="get" action="{form.action}#door-sizes" aria-label={m.doorSizesPick()}>
      <Layout pattern="cluster" gap="sm" align="end">
        {#each form.hidden as [key, value] (key)}<input type="hidden" name={key} {value} />{/each}
        {#each fields as field (field.name)}
          {#if fixed(field.side) && field.value === field.side?.minimum}
            <input type="hidden" name={field.name} value={field.value} />
          {:else}
            <TextField
              name={field.name}
              label={field.label}
              value={String(field.value)}
              inputmode="numeric"
              pattern="[1-9][0-9]*"
              required
              autocomplete="off"
              size="sm"
              width="xs"
            />
          {/if}
        {/each}
        <Button type="submit" size="sm">{m.doorSizesCalculate()}</Button>
      </Layout>
    </form>
    {#if at == null}
      {@const nearest = check.nearest ?? []}
      <Layout pattern="cluster" gap="xs" align="baseline">
        <Text as="span" size="sm">{m.doorSizesCannot({ opening: name(check.opening) })}</Text>
        {#if nearest.length > 0}<Text as="span" size="sm">{m.doorSizesNearest()}</Text>{/if}
        {#each nearest as opening, index (index)}
          <Text as="span" size="sm"
            ><Link href={buildHref(build.id, opening, "door-sizes")}>{name(opening)}</Link></Text
          >
        {/each}
      </Layout>
    {:else if !at.supported}
      <Text size="sm">{m.doorSizesMightReachDetail({ opening: name(at.opening) })}</Text>
    {:else}
      <Text size="sm" tone="muted"
        >{at.variant == null
          ? m.doorSizesCalculatedAt({ opening: name(at.opening) })
          : m.doorSizesCalculatedVariant({
              opening: name(at.opening),
              variant: at.variant,
            })}</Text
      >
      {#if measured.length > 0}
        <StatGroup layout="inline" items={measured} />
      {:else}
        <Text size="sm">{m.doorSizesNothingKnown()}</Text>
      {/if}
    {/if}
  {/if}
</Layout>
