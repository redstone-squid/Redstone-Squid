<script lang="ts">
  import type { Snippet } from "svelte";
  import BuildLabel from "./BuildLabel.svelte";
  import type { PublicBuildSummary } from "@/generated/types.gen";
  import { durationText } from "@/locales/durations";
  import { formatList } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import MetaList from "@/ui/content/MetaList.svelte";
  import Text from "@/ui/content/Text.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import BuildPreview from "./BuildPreview.svelte";
  import CreatorLinks from "@/features/catalogue/creators/CreatorLinks.svelte";
  import { listedOpening, scalingFacts } from "./door-sizes";
  import { buildHref, buildSize, catalogueVolume } from "./presentation";
  import { measurement } from "@/features/catalogue/measurements";

  /**
   * A build as one row of a `List`: thumbnail, title, linked creators, and its size and
   * opening time, or for a door of more than one size, the sizes it supports. Use it for search results, a creator's builds, and builds beside a record.
   * `missingFacts` names facts the build lacks for the comparison it is listed in.
   */
  type Props = {
    build: PublicBuildSummary;
    highlight?: Snippet<[string, string]>;
    children?: Snippet;
    missingFacts?: string[];
    density?: "comfortable" | "compact";
  };
  let { build, missingFacts = [], density = "comfortable", highlight, children }: Props = $props();
  const volume = $derived(catalogueVolume(build));
  const scaling = $derived(scalingFacts(build));
  const href = $derived(buildHref(build.id, listedOpening(build)));
  const facts = $derived(
    scaling ?? [
      ...(Object.values(build.dimensions).some((axis) => axis !== null)
        ? [measurement(buildSize(build.dimensions), build.dimensions_approximate)]
        : volume === null
          ? []
          : [volume]),
      ...(build.opening_time === null
        ? []
        : [
            m.buildOpensIn({
              time: measurement(durationText(build.opening_time), build.opening_time_approximate),
            }),
          ]),
    ],
  );
</script>

<ListItem {href} {density}>
  {#snippet title()}<BuildLabel {build} {highlight} />{/snippet}
  {#snippet leading()}
    <BuildPreview
      {href}
      {build}
      thumbnail={density === "compact" ? "square" : "wide"}
      class={density === "compact" ? "size-10 rounded-xs" : "w-24 rounded-xs"}
    />
  {/snippet}
  {#if build.creators.length > 0}<CreatorLinks creators={build.creators} {highlight} />{/if}
  {#if density === "comfortable" || scaling !== null}<MetaList size="xs" items={facts} />{/if}
  {#if missingFacts.length > 0}
    <Text size="sm" tone="warning">{m.buildMissingFacts({ facts: formatList(missingFacts) })}</Text>
  {/if}
  {@render children?.()}
</ListItem>
