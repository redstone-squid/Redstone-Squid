<script lang="ts">
  import type { PublicBuildSummary } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { openingSummary } from "@/locales/openings";
  import Text from "@/ui/content/Text.svelte";
  import DescriptionList from "@/ui/data/DescriptionList.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import BuildOpening from "./BuildOpening.svelte";
  import CreatorLinks from "@/features/catalogue/creators/CreatorLinks.svelte";
  import { buildSize, catalogueVolume } from "./presentation";
  import { measurement, timing, valueText } from "@/features/catalogue/measurements";

  /**
   * A build's creators and known measurements: one line for comparing cards, or with `detailed`
   * a labelled list with every formula of a complex opening. The measurements of a build with a
   * complex opening are those of one example, and the line says so.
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
  const weight = $derived(opening == null ? "semibold" : "normal");
  const tone = $derived(opening == null ? "default" : "muted");
</script>

{#if build.creators.length > 0}<CreatorLinks creators={build.creators} />{/if}
{#if detailed}
  {#if opening != null}<BuildOpening {opening} />{/if}
  <DescriptionList
    layout="inline"
    size="sm"
    items={[
      ...(time === null ? [] : [{ term: m.buildOpening(), value: time, numeric: true }]),
      ...(volume === null ? [] : [{ term: m.catalogueVolume(), value: volume, numeric: true }]),
      ...(size === null ? [] : [{ term: m.buildDimensions(), value: size, numeric: true }]),
    ]}
  />
{:else}
  {#if opening != null}
    <DescriptionList
      layout="inline"
      size="sm"
      items={[{ term: m.buildDoorSize(), value: openingSummary(opening) }]}
    />
  {/if}
  {#if time !== null || volume !== null || size !== null}
    <Layout pattern="cluster" gap="xs" align="baseline">
      {#if opening != null}<Text as="span" size="sm" tone="muted">{m.buildFactsExample()}</Text
        >{/if}
      {#if time !== null}
        <Text as="span" size="sm" tone="muted" numeric
          ><Text as="span" size="sm" {weight} {tone}>{valueText(time)}</Text>
          {m.buildFactsOpening()}</Text
        >
      {/if}
      {#if volume !== null}<Text as="span" size="sm" {weight} {tone} numeric>{volume}</Text>{/if}
      {#if size !== null}<Text as="span" size="sm" tone="muted" numeric>{size}</Text>{/if}
    </Layout>
  {/if}
{/if}
