<script lang="ts">
  import type { PublicBuildSummary } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import DescriptionList from "@/ui/data/DescriptionList.svelte";
  import CreatorLinks from "./CreatorLinks.svelte";
  import { buildSize, catalogueVolume, measurement, timing } from "./presentation";

  let { build }: { build: PublicBuildSummary } = $props();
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
<DescriptionList
  layout="inline"
  size="sm"
  items={[
    ...(size === null ? [] : [size]),
    {
      term: m.buildOpening(),
      value: timing(build.opening_time, undefined, build.opening_time_approximate),
      numeric: true,
    },
  ]}
/>
