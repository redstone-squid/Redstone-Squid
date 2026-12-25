<script lang="ts">
  import Tags from "@lucide/svelte/icons/tags";
  import type { TagSummary } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { officialTagRoute, tagsRoute } from "@/navigation/tags";
  import Button from "@/ui/actions/Button.svelte";
  import Text from "@/ui/content/Text.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { buildsRoute } from "@/features/catalogue/builds/builds-route";
  import TagsHeader from "./TagsHeader.svelte";

  /**
   * Community tags and measurements, by name. With `q`, the patterns and restrictions it matches come
   * first, so the filter finds any tag without knowing its kind. Community tags decide no record,
   * so they have no page of their own: a row links to the builds that carry the tag.
   */
  type Props = { community: TagSummary[]; official: TagSummary[]; q: string };
  let { community, official, q }: Props = $props();

  const patterns = $derived(official.filter((tag) => tag.kind === "pattern"));
  const restrictions = $derived(official.filter((tag) => tag.kind === "restriction"));
</script>

{#snippet officialSection(title: string, tags: TagSummary[])}
  {#if tags.length > 0}
    <Section {title}>
      <List>
        {#each tags as tag (tag.id)}
          <ListItem
            title={tag.name}
            href={officialTagRoute(tag)?.href()}
            description={tag.description ?? undefined}
          />
        {/each}
      </List>
    </Section>
  {/if}
{/snippet}

<Layout pattern="stack" gap="xl">
  <TagsHeader
    current="tags"
    title={m.tagsCommunity()}
    description={m.tagsCommunityDescription()}
    {q}
  />
  {@render officialSection(m.tagsPatterns(), patterns)}
  {@render officialSection(m.tagsRestrictions(), restrictions)}
  {#if community.length > 0}
    {#each [false, true] as measured (measured)}
      {@const group = community.filter((tag) => (tag.value_type !== "none") === measured)}
      {#if group.length}
        <Section title={measured ? m.tagsMeasurements() : m.tagsCommunity()}>
          <List>
            {#each group as tag (tag.id)}
              <ListItem
                title={tag.name}
                href={buildsRoute.href({ query: { tag: [tag.slug] } })}
                description={tag.description ?? undefined}
              >
                {#snippet meta()}
                  <Text size="sm" tone="muted">{m.tagsBuildCount({ count: tag.build_count })}</Text>
                {/snippet}
              </ListItem>
            {/each}
          </List>
        </Section>
      {/if}
    {/each}
  {:else if q === ""}
    <EmptyState icon={Tags} title={m.tagsCommunityEmpty()} />
  {:else if official.length === 0}
    <EmptyState icon={Tags} title={m.tagsNoMatches({ query: q })}>
      {#snippet actions()}
        <Button href={tagsRoute.href()}>{m.tagsShowAll()}</Button>
      {/snippet}
    </EmptyState>
  {/if}
</Layout>
