<script lang="ts">
  import { kindTab } from "@/features/catalogue/filters/catalogue-filters";
  import { buildKindLabel } from "@/locales/vocabulary.gen";
  import { buildRoute } from "@/navigation/builds";
  import BuildActions from "./BuildActions.svelte";
  import BuildLabel from "./BuildLabel.svelte";
  import Server from "@lucide/svelte/icons/server";
  import type { Snippet } from "svelte";
  import type { BuildDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import FactLine from "@/ui/content/FactLine.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import DescriptionList from "@/ui/data/DescriptionList.svelte";
  import { buildsRoute } from "./builds-route";
  import {
    categoryName,
    categoryRecordsHref,
    contendersHref,
  } from "@/features/catalogue/filters/category-links";
  import Layout from "@/ui/layout/Layout.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import BuildOverview from "./BuildOverview.svelte";
  import BuildReference from "./BuildReference.svelte";
  import BuildVersions from "./BuildVersions.svelte";
  import CreatorLinks from "@/features/catalogue/creators/CreatorLinks.svelte";
  import ListPosition from "@/features/catalogue/ListPosition.svelte";
  import { heldRecords } from "@/features/catalogue/records/held-records";
  import HeldRecords from "@/features/catalogue/records/HeldRecords.svelte";
  import RestrictionGroups from "@/features/catalogue/records/RestrictionGroups.svelte";
  import { buildTitle } from "./presentation";
  import { editionLabel } from "@/features/catalogue/releases";

  /**
   * A build's page: its media, headline timings and size, the records it holds and held,
   * the releases it works in, its specifications, credits, downloads, and the server that
   * sponsors it. The page supplies the favourite star, media gallery, version forms and
   * collection picker.
   *
   * A submission page shows the build under review with a status `notice` above the title
   * and `records` in place of the records it holds.
   */
  type Props = {
    build: BuildDetail;
    favourite?: Snippet;
    /** The absolute address of the published schematic, offered under Downloads. */
    schematicUrl?: string;
    collectionHref?: string;
    collections?: Snippet;
    media?: Snippet;
    /** The sizes an expandable door supports, measured at one of them. */
    sizes?: Snippet;
    versions?: Snippet;
    notice?: Snippet;
    records?: Snippet;
    /** The page above this one, when that isn't the build's category. */
    parent?: { label: string; href: string };
    /** The page of a build being written: no breadcrumbs, actions or link to its source post. */
    preview?: boolean;
    /** The page of a build in the review queue, which has its own navigation and measurements. */
    queued?: boolean;
  };
  let {
    build,
    favourite,
    schematicUrl,
    collectionHref,
    collections,
    media,
    sizes,
    versions,
    notice,
    records: recordsSection,
    parent,
    preview = false,
    queued = false,
  }: Props = $props();
  // The categories the build competes in, one per edition. Editions are named only when the
  // build has more than one; the breadcrumbs lead to the first category's builds, or to the
  // build's kind when it competes in none.
  const categories = $derived(build.record_categories ?? []);
  const named = $derived(categories.length > 1);
  const breadcrumbs = $derived.by(() => {
    if (preview || queued) return undefined;
    const current = { label: buildTitle(build) };
    if (parent) return { label: m.navBreadcrumbs(), items: [parent, current] };
    const [first] = categories;
    const name = first ? categoryName(first) : buildKindLabel(build.category);
    const category = first
      ? {
          label: named
            ? m.catalogueCategoryNameInEdition({ name, edition: editionLabel(first.edition) })
            : name,
          href: contendersHref(first),
        }
      : {
          label: name,
          href: buildsRoute.href({ query: { kind: kindTab(build.category) } }),
        };
    return {
      label: m.navBreadcrumbs(),
      items: [{ label: m.navBuilds(), href: buildsRoute.href() }, category, current],
    };
  });
  // A creator's name heads the page, so the catalogue name moves to the description.
  const subtitle = $derived(
    build.given_name == null
      ? build.catalogue_name.formal.second_line
      : build.catalogue_name.inline,
  );
  const records = $derived(build.records ?? []);
  const spans = $derived(build.multi_size_records ?? []);
  const held = $derived(heldRecords(recordsSection ? [] : records));
  // Links are untrusted input: only HTTPS ones are offered.
  const external = (url: string) =>
    URL.canParse(url) && url.startsWith("https://") ? [new URL(url)] : [];
  const website = $derived(external(build.sponsor?.website_url ?? "")[0]);
  const history = $derived([
    ...(build.submitted_at != null
      ? [{ term: m.buildSubmitted(), value: m.catalogueDate({ date: build.submitted_at }) }]
      : []),
    ...(build.approved_at != null
      ? [{ term: m.buildApproved(), value: m.catalogueDate({ date: build.approved_at }) }]
      : []),
    ...(build.last_edited
      ? [{ term: m.buildLastEdited(), value: m.catalogueDate({ date: build.last_edited.at }) }]
      : []),
  ]);
</script>

{#snippet creators()}<CreatorLinks creators={build.creators} />{/snippet}
{#snippet categoryRecords()}
  {#each categories as search (search.edition)}
    <Text as="span" size="sm"
      ><Link href={categoryRecordsHref(search)}
        >{named
          ? m.buildCategoryRecordsInEdition({ edition: editionLabel(search.edition) })
          : m.buildCategoryRecords()}</Link
      ></Text
    >
  {/each}
{/snippet}

<Layout pattern="stack" gap="xl">
  <PageHeader
    description={subtitle ?? undefined}
    byline={build.creators.length > 0 ? creators : undefined}
    {breadcrumbs}
    {notice}
  >
    {#snippet position()}{#if !preview && !queued}<ListPosition />{/if}{/snippet}
    {#snippet title()}<BuildLabel {build} formal subtitle={false} />{/snippet}
    {#snippet meta()}
      {#if build.original_message_url != null && !preview}
        <Text as="span" size="sm"
          ><Link href={build.original_message_url} externalLabel={m.catalogueExternal()}
            >{m.buildOriginalMessage()}</Link
          ></Text
        >
      {/if}
    {/snippet}
    {#snippet actions()}
      {#if !preview && !queued}<BuildActions
          {build}
          {favourite}
          {collectionHref}
          {collections}
        />{/if}
    {/snippet}
  </PageHeader>
  {#if build.predecessor_id}
    <Section title={m.buildIterationChanges()}>
      <Link href={buildRoute({ id: build.predecessor_id }).href()}
        >{m.buildIterationBasedOn({ id: build.predecessor_id })}</Link
      >
      <p>{build.iteration_note}</p>
      {#each build.measurement_changes ?? [] as change (change.label)}
        <p>
          {change.label} · {change.before ?? m.buildIterationNew()} → {change.after ??
            m.buildTimingUnknown()}
          {change.unit === "blocks" ? m.draftUnitBlocks() : m.draftUnitGameTicks()}
        </p>
      {/each}
    </Section>
  {/if}
  {#if build.successor_ids?.length}
    <Section title={m.buildIterationList()}>
      {#each build.successor_ids as id (id)}<Link href={buildRoute({ id }).href()}
          >{m.buildIterationBuild({ id })}</Link
        >{/each}
    </Section>
  {/if}
  <BuildOverview {build} {media} {sizes} figures={!queued}>
    {#if held.categories.length > 0}
      <Section id="build-records" title={m.buildRecords()} actions={categoryRecords}>
        <HeldRecords categories={held.categories} />
      </Section>
    {/if}
  </BuildOverview>
  {#if recordsSection}
    {@render recordsSection()}
  {:else if held.rest.length > 0 || spans.length > 0}
    {#if held.categories.length > 0}
      <Section title={m.buildMoreRecords()}
        ><RestrictionGroups groups={held.rest} {spans} /></Section
      >
    {:else}
      <Section id="build-records" title={m.buildRecords()} actions={categoryRecords}>
        <RestrictionGroups groups={held.rest} {spans} />
      </Section>
    {/if}
  {/if}
  {#if versions}
    {@render versions()}
  {:else}
    <BuildVersions {build} />
  {/if}
  <BuildReference {build} {schematicUrl} />
  {#if build.sponsor}
    <Layout pattern="stack" gap="xs">
      <FactLine icon={Server} label={m.buildSponsor()}>
        {#if build.sponsor.display_name}<Text as="span" size="sm" weight="semibold"
            >{build.sponsor.display_name}</Text
          >{/if}
        {#if build.sponsor.address}<span>{build.sponsor.address}</span>{/if}
        {#if website}
          <Link href={website.href} externalLabel={m.catalogueExternal()}>{website.host}</Link>
        {/if}
      </FactLine>
      {#if build.sponsor.description}<Text size="sm" tone="muted">{build.sponsor.description}</Text
        >{/if}
    </Layout>
  {/if}
  {#if history.length > 0}
    <DescriptionList layout="inline" size="sm" items={history} />
  {/if}
</Layout>
