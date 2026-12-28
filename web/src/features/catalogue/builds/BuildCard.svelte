<script lang="ts">
  import BuildLabel from "./BuildLabel.svelte";
  import type { PublicBuildSummary } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import Card from "@/ui/data/Card.svelte";
  import BuildFacts from "./BuildFacts.svelte";
  import BuildPreview from "./BuildPreview.svelte";
  import CreatorLinks from "@/features/catalogue/creators/CreatorLinks.svelte";
  import { listedOpening } from "./door-sizes";
  import { buildHref } from "./presentation";

  /**
   * A public build as a card linking to its page. `priority` loads the preview first, for the
   * first card above the fold. `missingFacts` names facts the build lacks for a comparison the
   * card is shown in. `compact` keeps the image, title, and creators, for galleries where the
   * measurements would crowd the grid. `detailed` lists every formula of a complex opening, for
   * a hover card. A door listed at one opening links to its page at that opening.
   */
  type Props = {
    build: PublicBuildSummary;
    as?: "article" | "li" | "div";
    headingLevel?: 2 | 3;
    priority?: boolean;
    missingFacts?: string[];
    compact?: boolean;
    detailed?: boolean;
  };
  let {
    build,
    as = "article",
    headingLevel = 3,
    priority = false,
    missingFacts = [],
    compact = false,
    detailed = false,
  }: Props = $props();
</script>

<Card
  {as}
  href={buildHref(build.id, listedOpening(build))}
  {headingLevel}
  padding={compact ? "sm" : "md"}
>
  {#snippet title()}<BuildLabel {build} />{/snippet}
  {#snippet media()}
    <BuildPreview {build} {priority} />
  {/snippet}
  {#if compact}
    {#if build.creators.length > 0}<CreatorLinks creators={build.creators} />{/if}
  {:else}
    <BuildFacts {build} {detailed} />
  {/if}
  {#if build.holds_record}
    <Text size="sm">{m.buildHoldsRecord()}</Text>
  {/if}
  {#if missingFacts.length > 0}
    <Text size="sm" tone="warning">{m.buildMissingFacts({ facts: formatList(missingFacts) })}</Text>
  {/if}
</Card>
