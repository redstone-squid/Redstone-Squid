<script lang="ts">
  import type { PublicBuildSummary } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import DescriptionList from "@/ui/data/DescriptionList.svelte";
  import CreatorLinks from "./CreatorLinks.svelte";
  import { buildSize, timing } from "./presentation";

  let { build }: { build: PublicBuildSummary } = $props();
</script>

{#if build.creators.length > 0}<CreatorLinks creators={build.creators} />{/if}
<DescriptionList
  layout="inline"
  size="sm"
  items={[
    { term: m.buildDimensions(), value: buildSize(build.dimensions), numeric: true },
    { term: m.buildOpening(), value: timing(build.opening_time), numeric: true },
  ]}
/>
