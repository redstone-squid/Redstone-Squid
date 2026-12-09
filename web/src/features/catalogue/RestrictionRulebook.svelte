<script lang="ts">
  import SearchX from "@lucide/svelte/icons/search-x";
  import type { TagSummary } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { restrictionTypeLabel } from "@/locales/vocabulary.gen";
  import { restrictionRoute, restrictionsRoute } from "@/navigation/tags";
  import Button from "@/ui/actions/Button.svelte";
  import Text from "@/ui/content/Text.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import TagsHeader from "./TagsHeader.svelte";
  import TierLadder from "./TierLadder.svelte";
  import { appliesToText, restrictionSections } from "./tags";

  /**
   * Every restriction by type, in the door rules' order. A family is one row: its name, its
   * tiers strongest first, and what it is about; each tier's own page explains the tier.
   * `matches` holds the IDs the `q` filter kept, or null without a filter.
   */
  type Props = { restrictions: TagSummary[]; matches: number[] | null; q: string };
  let { restrictions, matches, q }: Props = $props();

  const sections = $derived(restrictionSections(restrictions, matches));
</script>

<Layout pattern="stack" gap="xl">
  <TagsHeader
    current="restrictions"
    title={m.tagsRestrictions()}
    description={m.tagsRestrictionsDescription()}
    {q}
  />
  {#each sections as section (section.type)}
    <Section title={restrictionTypeLabel(section.type) ?? section.type}>
      <List>
        {#each section.rows as row (row.kind === "family" ? row.family.key : row.tag.id)}
          {#if row.kind === "family"}
            <ListItem title={row.family.name} description={row.family.description}>
              <TierLadder tiers={row.tiers} label={m.tagsTiersOf({ family: row.family.name })} />
            </ListItem>
          {:else}
            {@const scope = appliesToText(row.tag)}
            <ListItem
              title={row.tag.name}
              href={restrictionRoute({ slug: row.tag.slug }).href()}
              description={row.tag.description ?? undefined}
            >
              {#if scope !== null}<Text size="sm" tone="muted">{scope}</Text>{/if}
            </ListItem>
          {/if}
        {/each}
      </List>
    </Section>
  {:else}
    <EmptyState icon={SearchX} title={m.tagsNoMatches({ query: q })}>
      {#snippet actions()}
        <Button href={restrictionsRoute.href()}>{m.tagsShowAll()}</Button>
      {/snippet}
    </EmptyState>
  {/each}
</Layout>
