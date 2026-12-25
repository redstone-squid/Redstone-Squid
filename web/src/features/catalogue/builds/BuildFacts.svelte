<script lang="ts">
  import type { PublicBuildSummary } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { openingSummary } from "@/locales/openings";
  import DescriptionList from "@/ui/data/DescriptionList.svelte";
  import BuildOpening from "./BuildOpening.svelte";
  import CreatorLinks from "@/features/catalogue/creators/CreatorLinks.svelte";
  import { buildSize, catalogueVolume } from "./presentation";
  import { measurement, timing } from "@/features/catalogue/measurements";

  /** A build's creators and measurements. `detailed` lists every formula of a complex opening. */
  let { build, detailed = false }: { build: PublicBuildSummary; detailed?: boolean } = $props();
  const opening = $derived(build.catalogue_name.opening);
  const volume = $derived(catalogueVolume(build));
  const size = $derived(
    Object.values(build.dimensions).some((axis) => axis !== null)
      ? {
          term: m.buildDimensions(),
          value: measurement(buildSize(build.dimensions), build.dimensions_approximate),
          numeric: true,
        }
      : volume === null
        ? null
        : { term: m.catalogueVolume(), value: volume, numeric: true },
  );
</script>

{#if build.creators.length > 0}<CreatorLinks creators={build.creators} />{/if}
{#if detailed && opening != null}<BuildOpening {opening} />{/if}
<DescriptionList
  layout="inline"
  size="sm"
  items={[
    ...(opening == null || detailed
      ? []
      : [{ term: m.buildDoorSize(), value: openingSummary(opening) }]),
    ...(size === null ? [] : [size]),
    {
      term: m.buildOpening(),
      value: timing(build.opening_time, undefined, build.opening_time_approximate),
      numeric: true,
    },
  ]}
/>
