<script lang="ts">
  import BuildLabel from "./BuildLabel.svelte";
  import type { PublicBuildSummary } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import Card from "@/ui/data/Card.svelte";
  import BuildFacts from "./BuildFacts.svelte";
  import BuildPreview from "./BuildPreview.svelte";
  import CreatorLinks from "./CreatorLinks.svelte";
  import { buildHref } from "./presentation";

  /**
   * A public build as a card linking to its page. `category` is the label for its kind;
   * `priority` loads the preview first, for the first card above the fold. `missingFacts`
   * names facts the build lacks for a comparison the card is shown in. `compact` keeps the
   * image, title, and creators, for galleries where the measurements would crowd the grid.
   */
  type Props = {
    build: PublicBuildSummary;
    category: string;
    as?: "article" | "li";
    headingLevel?: 2 | 3;
    priority?: boolean;
    missingFacts?: string[];
    compact?: boolean;
  };
  let {
    build,
    category,
    as = "article",
    headingLevel = 3,
    priority = false,
    missingFacts = [],
    compact = false,
  }: Props = $props();
  const heldRecords = $derived(build.record_summary?.held_count ?? 0);
</script>

<Card {as} href={buildHref(build.id)} {headingLevel} padding={compact ? "sm" : "md"}>
  {#snippet title()}<BuildLabel {build} />{/snippet}
  {#snippet media()}
    <BuildPreview {build} {priority} />
  {/snippet}
  <Text size="sm" tone="muted">{category}</Text>
  {#if compact}
    {#if build.creators.length > 0}<CreatorLinks creators={build.creators} />{/if}
  {:else}
    <BuildFacts {build} />
  {/if}
  {#if heldRecords > 0}
    <Text size="sm">{m.buildHoldsRecords({ count: heldRecords })}</Text>
  {/if}
  {#if missingFacts.length > 0}
    <Text size="sm" tone="warning">{m.buildMissingFacts({ facts: formatList(missingFacts) })}</Text>
  {/if}
</Card>
