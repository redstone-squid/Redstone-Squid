<script lang="ts">
  import {
    buildRoute,
    buildIterationRoute,
    buildEditRoute,
    buildReportRoute,
    buildCategoryRoute,
  } from "@/navigation/builds";
  import BuildLabel from "./BuildLabel.svelte";
  import ListPlus from "@lucide/svelte/icons/list-plus";
  import Flag from "@lucide/svelte/icons/flag";
  import Shapes from "@lucide/svelte/icons/shapes";
  import GitBranchPlus from "@lucide/svelte/icons/git-branch-plus";
  import Pencil from "@lucide/svelte/icons/pencil";
  import Trophy from "@lucide/svelte/icons/trophy";
  import type { Snippet } from "svelte";
  import type { BuildDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Button from "@/ui/actions/Button.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import DescriptionList from "@/ui/data/DescriptionList.svelte";
  import { buildsRoute } from "./builds-route";
  import { categoryName, categoryRecordsHref, contendersHref } from "./category-links";
  import Layout from "@/ui/layout/Layout.svelte";
  import Menu from "@/ui/overlays/Menu.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import BuildOverview from "./BuildOverview.svelte";
  import BuildReference from "./BuildReference.svelte";
  import BuildVersions from "./BuildVersions.svelte";
  import CreatorLinks from "./CreatorLinks.svelte";
  import RecordFamilies from "./RecordFamilies.svelte";
  import { buildName, editionLabel } from "./presentation";

  /**
   * A build's page: its media, headline timings and size, the records it holds and held,
   * the releases it works in, its specifications, credits, downloads, and the server that
   * sponsors it. The page supplies the favourite star, media gallery, version forms and
   * collection picker.
   *
   * A submission page shows the build under review with a status `notice` above the title,
   * `records` in place of the records it holds, and its review as `children` right after them,
   * ahead of the reference sections reviewers rarely need first.
   */
  type Props = {
    build: BuildDetail;
    favourite?: Snippet;
    collectionHref?: string;
    collections?: Snippet;
    media?: Snippet;
    versions?: Snippet;
    notice?: Snippet;
    records?: Snippet;
    children?: Snippet;
  };
  let {
    build,
    favourite,
    collectionHref,
    collections,
    media,
    versions,
    notice,
    records: recordsSection,
    children,
  }: Props = $props();
  // The categories the build competes in, one per edition. Editions are named only when the
  // build has more than one; the breadcrumbs lead to the first category's builds.
  const categories = $derived(build.record_categories ?? []);
  const named = $derived(categories.length > 1);
  const breadcrumbs = $derived.by(() => {
    const [first] = categories;
    if (first === undefined) return undefined;
    const name = categoryName(first);
    return {
      label: m.catalogueCategoryLinks(),
      items: [
        { label: m.navBuilds(), href: buildsRoute.href() },
        {
          label: named
            ? m.catalogueCategoryNameInEdition({ name, edition: editionLabel(first.edition) })
            : name,
          href: contendersHref(first),
        },
        { label: buildName(build) },
      ],
    };
  });
  // A creator's name heads the page, so the catalogue name moves to the description.
  const subtitle = $derived(
    build.given_name == null
      ? build.catalogue_name.formal.second_line
      : build.catalogue_name.inline,
  );
  const records = $derived(build.records ?? []);
  const relatedRecords = $derived(
    records.length > 0
      ? [{ label: m.catalogueRelatedRecords(), href: "#build-records", icon: Trophy }]
      : [],
  );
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

<Layout pattern="stack" gap="xl">
  <PageHeader
    description={subtitle ?? undefined}
    byline={build.creators.length > 0 ? creators : undefined}
    {breadcrumbs}
    {notice}
    related={recordsSection || relatedRecords.length === 0
      ? undefined
      : { label: m.buildRelated(), items: relatedRecords }}
  >
    {#snippet title()}<BuildLabel {build} formal subtitle={false} />{/snippet}
    {#snippet meta()}
      {#if build.original_message_url}
        <Text as="span" size="sm"
          ><Link href={build.original_message_url} externalLabel={m.catalogueExternal()}
            >{m.buildOriginalMessage()}</Link
          ></Text
        >
      {/if}
    {/snippet}
    {#snippet actions()}
      {#if build.status === "approved"}{@render favourite?.()}{/if}
      {#if build.viewer && build.viewer.edit_mode !== "unavailable"}
        <form method="post" action={buildEditRoute({ id: build.id }).href()}>
          <Button type="submit" icon={Pencil}>
            {build.viewer.edit_mode === "propose" ? m.submissionEdit() : m.submissionEditBuild()}
          </Button>
        </form>
      {/if}
      {#if build.status === "approved"}
        <Menu
          nojs
          label={m.catalogueMore()}
          trigger={{ label: m.catalogueMore() }}
          items={[
            ...(collectionHref !== undefined
              ? [{ label: m.collectionsAddAction(), href: collectionHref, icon: ListPlus }]
              : []),
            ...(build.viewer && build.viewer.edit_mode !== "unavailable"
              ? [
                  {
                    label: m.buildIterationSubmit(),
                    href: buildIterationRoute({ id: build.id }).href(),
                    icon: GitBranchPlus,
                  },
                ]
              : []),
            ...(build.viewer?.can_change_category === true
              ? [
                  {
                    label: m.buildCategoryChange(),
                    href: buildCategoryRoute({ id: build.id }).href(),
                    icon: Shapes,
                  },
                ]
              : []),
            {
              label: m.buildReport(),
              href: buildReportRoute({ id: build.id }).href(),
              icon: Flag,
            },
          ]}
        />
        {@render collections?.()}
      {/if}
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
  <BuildOverview {build} {media} />
  {#if recordsSection}
    {@render recordsSection()}
  {:else if records.length > 0}
    <Section id="build-records" title={m.buildRecords()}>
      {#snippet actions()}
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
      <RecordFamilies families={records} />
    </Section>
  {/if}
  {@render children?.()}
  {#if versions}
    {@render versions()}
  {:else}
    <BuildVersions {build} />
  {/if}
  <BuildReference {build} />
  {#if build.sponsor}
    <Section title={m.buildSponsor()} surface>
      <Layout pattern="stack" gap="xs">
        <Text weight="semibold">{build.sponsor.display_name ?? build.sponsor.address ?? ""}</Text>
        {#if build.sponsor.address}<Text size="sm" tone="muted">{build.sponsor.address}</Text>{/if}
        {#if build.sponsor.description}<Text size="sm">{build.sponsor.description}</Text>{/if}
        {#if website}
          <Link href={website.href} variant="standalone" externalLabel={m.catalogueExternal()}>
            {website.host}
          </Link>
        {/if}
      </Layout>
    </Section>
  {/if}
  {#if history.length > 0}
    <DescriptionList layout="inline" size="sm" items={history} />
  {/if}
</Layout>
