<script lang="ts">
  import Bell from "@lucide/svelte/icons/bell";
  import BellOff from "@lucide/svelte/icons/bell-off";
  import Blocks from "@lucide/svelte/icons/blocks";
  import Search from "@lucide/svelte/icons/search";
  import Trophy from "@lucide/svelte/icons/trophy";
  import type { Snippet } from "svelte";
  import type {
    PublicBuildSummary,
    PublicRecordSummary,
    TagDetail,
    TagSummary,
  } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import { patternGroupLabel, restrictionTypeLabel } from "@/locales/vocabulary.gen";
  import { buildsRoute } from "./builds-route";
  import { recordsRoute } from "./records-route";
  import {
    DOOR_RULES_URL,
    patternsRoute,
    restrictionRoute,
    restrictionsRoute,
  } from "@/navigation/tags";
  import Button from "@/ui/actions/Button.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import RelatedLinks from "@/ui/patterns/RelatedLinks.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import BuildCard from "./BuildCard.svelte";
  import PatternPicture from "./PatternPicture.svelte";
  import RecordRow from "./RecordRow.svelte";
  import { buildHref, categoryLabel } from "./presentation";
  import { appliesToText, broaderTiers } from "./tags";

  /**
   * One pattern or restriction: what it looks like or requires, then where it is used. A
   * pattern leads with its pictures. A restriction tier is explained beside its family, every
   * tier with its own definition, since a tier means most compared with the others.
   *
   * Follow is a POST form answered by the page; `signInHref` is for anonymous visitors.
   */
  type Props = {
    tag: TagDetail;
    builds: PublicBuildSummary[];
    records: PublicRecordSummary[];
    /** The tag's family in rules order, strongest first; empty outside a family. */
    family: TagSummary[];
    signInHref: string;
    /** The Add to collection picker, beside the follow button. */
    collections?: Snippet;
  };
  let { tag, builds, records, family, signInHref, collections }: Props = $props();

  const pattern = $derived(tag.kind === "pattern");
  const section = $derived(
    pattern
      ? tag.group == null
        ? null
        : patternGroupLabel(tag.group)
      : (restrictionTypeLabel(tag.restriction_type ?? "") ?? null),
  );
  const breadcrumbs = $derived({
    label: m.tagsBreadcrumbs(),
    items: [
      pattern
        ? { label: m.tagsPatterns(), href: patternsRoute.href() }
        : { label: m.tagsRestrictions(), href: restrictionsRoute.href() },
      ...(section === null ? [] : [{ label: section }]),
      { label: tag.name },
    ],
  });
  const scope = $derived(appliesToText(tag));
  const self = $derived(family.find((tier) => tier.id === tag.id));
  const alsoCounts = $derived(self === undefined ? [] : broaderTiers(self, family));
  const viewer = $derived(tag.viewer ?? null);
  const filter = $derived(pattern ? { pattern: [tag.slug] } : { restriction: [tag.slug] });
  const recordsHref = $derived(
    recordsRoute(tag.edition ?? "Java").href({
      query: {
        ...filter,
        kind: tag.applies_to.length === 1 && tag.applies_to[0] === "Door" ? null : "all",
      },
    }),
  );
  const buildsHref = $derived(buildsRoute.href({ query: { tag: [tag.slug] } }));
</script>

{#snippet actions()}
  <Button href={buildsHref} variant="primary" icon={Search}
    >{m.tagsSearchBuilds({ name: tag.name })}</Button
  >
  {#if viewer === null}
    <Button href={signInHref} icon={Bell}>{m.tagsFollow()}</Button>
  {:else if viewer.filter_subscription_id === null}
    <form method="post">
      <Button type="submit" name="action" value="follow" icon={Bell}>{m.tagsFollow()}</Button>
    </form>
  {:else}
    <form method="post">
      <Button
        type="submit"
        name="action"
        value="unfollow"
        icon={BellOff}
        aria-pressed="true"
        title={m.tagsUnfollow()}>{m.tagsFollowing()}</Button
      >
    </form>
  {/if}
  {@render collections?.()}
{/snippet}

{#snippet meta()}
  {#if tag.aliases.length > 0}
    <Text size="sm" tone="muted">{m.tagsAlsoCalled({ names: formatList(tag.aliases) })}</Text>
  {/if}
{/snippet}

<Layout pattern="stack" gap="xl">
  <Layout pattern="stack" gap="md">
    <PageHeader
      title={tag.name}
      {breadcrumbs}
      meta={tag.aliases.length > 0 ? meta : undefined}
      {actions}
    />
    <RelatedLinks
      label={m.tagsRelated({ name: tag.name })}
      items={[
        {
          label: m.tagsRelatedBuilds({ count: tag.build_count }),
          count: String(tag.build_count),
          href: buildsHref,
          icon: Blocks,
        },
        {
          label: m.tagsRelatedRecords({ count: tag.record_count }),
          count: String(tag.record_count),
          href: recordsHref,
          icon: Trophy,
        },
      ]}
    />
  </Layout>

  {#if pattern && (tag.illustration != null || tag.example != null)}
    <Layout pattern="stack" gap="xs">
      <PatternPicture pattern={tag} priority />
      {#if tag.illustration == null && tag.example != null}
        <Text size="sm" tone="muted"
          >{m.tagsExamplePrefix()}
          <Link href={buildHref(tag.example.build_id)}>{tag.example.name}</Link></Text
        >
      {/if}
    </Layout>
  {/if}

  <Section title={m.tagsDefinition()}>
    <Layout pattern="stack" gap="sm">
      <Text>{tag.description ?? m.tagsNoDefinition()}</Text>
      {#if scope !== null}<Text size="sm" tone="muted">{scope}</Text>{/if}
      <Link href={DOOR_RULES_URL} variant="standalone" externalLabel={m.catalogueExternal()}
        >{m.tagsDoorRules()}</Link
      >
    </Layout>
  </Section>

  {#if tag.family != null && family.length > 0}
    <Section title={tag.family.name} description={tag.family.description}>
      <Layout pattern="stack" gap="sm">
        {#if alsoCounts.length > 0}
          <Text
            >{m.tagsAlsoCounts({
              name: tag.name,
              tiers: formatList(alsoCounts.map((tier) => tier.name)),
            })}</Text
          >
        {/if}
        <List as="ol" label={m.tagsTiersOf({ family: tag.family.name })}>
          {#each family as tier (tier.id)}
            {@const current = tier.id === tag.id}
            <ListItem
              title={tier.name}
              href={current ? undefined : restrictionRoute({ slug: tier.slug }).href()}
              description={tier.description ?? undefined}
            >
              {#snippet meta()}
                {#if current}<Badge>{m.tagsThisTier()}</Badge>{/if}
              {/snippet}
            </ListItem>
          {/each}
        </List>
      </Layout>
    </Section>
  {/if}

  <Layout pattern="grid" min="card-wide" gap="xl" align="start">
    <Section title={m.tagsNewestBuilds()}>
      {#snippet actions()}
        {#if builds.length > 0}<Link href={buildsHref}>{m.tagsAllBuilds()}</Link>{/if}
      {/snippet}
      {#if builds.length === 0}
        <EmptyState icon={Blocks} title={m.tagsNoBuilds()} />
      {:else}
        <Layout as="ul" pattern="grid" min="card" gap="md">
          {#each builds as build (build.id)}
            <BuildCard {build} category={categoryLabel(build.category)} as="li" compact />
          {/each}
        </Layout>
      {/if}
    </Section>
    <Section title={m.tagsRecords()}>
      {#snippet actions()}
        {#if records.length > 0}<Link href={recordsHref}>{m.tagsAllRecords()}</Link>{/if}
      {/snippet}
      {#if records.length === 0}
        <EmptyState icon={Trophy} title={m.tagsNoRecords()} />
      {:else}
        <List>
          {#each records as record (record.record_id)}
            <RecordRow {record} />
          {/each}
        </List>
      {/if}
    </Section>
  </Layout>
</Layout>
