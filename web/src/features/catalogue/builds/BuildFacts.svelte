<script lang="ts">
  import type { PublicBuildSummary } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import MetaList from "@/ui/content/MetaList.svelte";
  import DescriptionList from "@/ui/data/DescriptionList.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import BuildOpening from "./BuildOpening.svelte";
  import CreatorLinks from "@/features/catalogue/creators/CreatorLinks.svelte";
  import { scalingFacts } from "./door-sizes";
  import { buildSize, catalogueVolume } from "./presentation";
  import { measurement, timing, valueText } from "@/features/catalogue/measurements";

  /**
   * A build's creators and known measurements: one line for comparing cards, or with `detailed`
   * a labelled list. A door of more than one size shows the sizes it supports instead, since its
   * own measurements are those of one example, and with `detailed` every opening formula.
   */
  let { build, detailed = false }: { build: PublicBuildSummary; detailed?: boolean } = $props();
  const opening = $derived(build.catalogue_name.opening);
  const volume = $derived(catalogueVolume(build));
  const size = $derived(
    Object.values(build.dimensions).some((axis) => axis !== null)
      ? measurement(buildSize(build.dimensions), build.dimensions_approximate)
      : null,
  );
  const time = $derived(
    build.opening_time === null
      ? null
      : timing(build.opening_time, undefined, build.opening_time_approximate),
  );
  const scaling = $derived(scalingFacts(build));
</script>

{#if build.creators.length > 0}<CreatorLinks creators={build.creators} />{/if}
{#if scaling !== null}
  {#if detailed && opening != null}<BuildOpening {opening} />{/if}
  <MetaList items={scaling} />
{:else if detailed}
  <DescriptionList
    layout="inline"
    size="sm"
    items={[
      ...(time === null ? [] : [{ term: m.buildOpening(), value: time, numeric: true }]),
      ...(volume === null ? [] : [{ term: m.catalogueVolume(), value: volume, numeric: true }]),
      ...(size === null ? [] : [{ term: m.buildDimensions(), value: size, numeric: true }]),
    ]}
  />
{:else if time !== null || volume !== null || size !== null}
  <Layout pattern="cluster" gap="xs" align="baseline">
    {#if time !== null}
      <Text as="span" size="sm" tone="muted" numeric
        ><Text as="span" size="sm" weight="semibold" tone="default">{valueText(time)}</Text>
        {m.buildFactsOpening()}</Text
      >
    {/if}
    {#if volume !== null}<Text as="span" size="sm" weight="semibold" numeric>{volume}</Text>{/if}
    {#if size !== null}<Text as="span" size="sm" tone="muted" numeric>{size}</Text>{/if}
  </Layout>
{/if}
