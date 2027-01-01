<script lang="ts">
  import SearchX from "@lucide/svelte/icons/search-x";
  import type { TagSummary } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { patternGroupLabel } from "@/locales/vocabulary.gen";
  import { patternRoute, patternsRoute } from "@/navigation/tags";
  import Button from "@/ui/actions/Button.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Card from "@/ui/data/Card.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import PatternPicture from "./PatternPicture.svelte";
  import TagsHeader from "./TagsHeader.svelte";
  import { patternSections } from "./tags";

  /**
   * Every pattern as a picture card, in the door rules' sections. Modifiers change another
   * pattern, so a picture of one alone would mean nothing: they come first, as rows that say what
   * they do.
   */
  type Props = { patterns: TagSummary[]; q: string };
  let { patterns, q }: Props = $props();

  const sections = $derived(patternSections(patterns));
  const firstPicture = $derived(
    sections.find((section) => section.group !== "modifier")?.patterns[0],
  );
  const href = (pattern: TagSummary) => patternRoute({ slug: pattern.slug }).href();
</script>

<Layout pattern="stack" gap="xl">
  <TagsHeader
    current="patterns"
    title={m.tagsPatterns()}
    description={m.tagsPatternsDescription()}
    {q}
  />
  {#each sections as section (section.group)}
    <Section
      title={section.group === "entrance" ? m.tagsEntrances() : patternGroupLabel(section.group)}
    >
      {#if section.group === "modifier"}
        <List>
          {#each section.patterns as pattern (pattern.id)}
            <ListItem
              title={pattern.name}
              href={href(pattern)}
              description={pattern.description ?? undefined}
            />
          {/each}
        </List>
      {:else}
        <Layout as="ul" pattern="grid" min="card" gap="md">
          {#each section.patterns as pattern (pattern.id)}
            <Card as="li" padding="sm" title={pattern.name} href={href(pattern)}>
              {#snippet media()}
                <PatternPicture {pattern} priority={pattern === firstPicture} />
              {/snippet}
              <Text size="sm" tone="muted">
                {pattern.illustration == null && pattern.example != null
                  ? m.tagsExample({ build: pattern.example.name })
                  : m.tagsBuildCount({ count: pattern.build_count })}
              </Text>
            </Card>
          {/each}
        </Layout>
      {/if}
    </Section>
  {:else}
    <EmptyState icon={SearchX} title={m.tagsNoMatches({ query: q })}>
      {#snippet actions()}
        <Button href={patternsRoute.href()}>{m.tagsShowAll()}</Button>
      {/snippet}
    </EmptyState>
  {/each}
</Layout>
