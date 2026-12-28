<script lang="ts">
  import Ellipsis from "@lucide/svelte/icons/ellipsis";
  import Flag from "@lucide/svelte/icons/flag";
  import History from "@lucide/svelte/icons/history";
  import ListPlus from "@lucide/svelte/icons/list-plus";
  import { groupBy } from "es-toolkit";
  import type { Snippet } from "svelte";
  import type { CatalogueName, RecordView, ReleaseRun } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import {
    recordCriterionLabel,
    recordFactLabel,
    versionScopeLabel,
  } from "@/locales/vocabulary.gen";
  import DataTable from "@/ui/table/DataTable.svelte";
  import type { DataTableColumn } from "@/ui/table/types";
  import Heading from "@/ui/content/Heading.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import DescriptionList from "@/ui/data/DescriptionList.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import StatGroup from "@/ui/data/StatGroup.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Tabs from "@/ui/navigation/Tabs.svelte";
  import Menu from "@/ui/overlays/Menu.svelte";
  import Picker from "@/ui/overlays/Picker.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import BuildActions from "@/features/catalogue/builds/BuildActions.svelte";
  import BuildCard from "@/features/catalogue/builds/BuildCard.svelte";
  import BuildLabel from "@/features/catalogue/builds/BuildLabel.svelte";
  import BuildOverview from "@/features/catalogue/builds/BuildOverview.svelte";
  import BuildReference from "@/features/catalogue/builds/BuildReference.svelte";
  import BuildRow from "@/features/catalogue/builds/BuildRow.svelte";
  import CreatorLinks from "@/features/catalogue/creators/CreatorLinks.svelte";
  import FollowRecord, { type RecordFollow } from "./FollowRecord.svelte";
  import HolderTimeline from "./HolderTimeline.svelte";
  import RecordHistoryChart from "./RecordHistoryChart.svelte";
  import ListPosition from "@/features/catalogue/ListPosition.svelte";
  import OpeningRegions from "./OpeningRegions.svelte";
  import RecordFrontier from "./RecordFrontier.svelte";
  import {
    buildHref,
    buildName,
    buildTitle,
    holderBuild,
  } from "@/features/catalogue/builds/presentation";
  import { editionLabel, releaseNumber, releaseRangeText } from "@/features/catalogue/releases";
  import { recordHref, recordReportHref, spanDestination } from "./presentation";
  import { recordMeasurements, valueText } from "@/features/catalogue/measurements";
  import { tableLabels } from "@/features/catalogue/tables";
  import { tagListParts, linkPreview } from "@/features/catalogue/links";
  import { openingSides } from "@/features/catalogue/filters/door-opening";
  import {
    categoryName,
    categoryRecordsHref,
    contendersHref,
  } from "@/features/catalogue/filters/category-links";
  import { CRITERION_COLUMNS, recordsRoute } from "./records-route";

  /**
   * A record's page: the number that decides it and its holder, the builds tied with it,
   * the builds that could take it once their missing facts are known, and for a smallest door,
   * who holds it at other opening sizes. A sole holder is shown as on its own page, with its
   * own actions beside its name. Shared records show the first missing tiebreaker.
   *
   * Records won on a measurement also show who held them before. A "first" record leaves that
   * out, since nobody can beat a date and it only changes when one is corrected, and so does a
   * frontier, which is a staircase of builds instead of one holder.
   *
   * The page shows one scope, all-time or a release, picked at the end of the tabs that switch
   * to the category's other criteria. When the holder changed between releases, a table shows
   * who held it across each run of releases. `media` replaces the sole holder's static gallery, and `frontierChart` the static
   * frontier chart, such as with hydrated ones. The record's More menu holds Add to collection,
   * at `collectionHref` until `collections` enhances it, and Report, a form for saying another
   * build should hold it. `favourite`, `holderCollectionHref` and `holderCollections` do the
   * same for the sole holder's actions. `variants` sits under the title and changes the category.
   */
  // With fewer past holders the list below says it all.
  const CHARTED_HOLDERS = 3;

  type Props = {
    record: RecordView;
    requestedScope?: string;
    /** Omitted when the scope can't be followed. */
    follow?: RecordFollow;
    /** The absolute address of the sole holder's published schematic, offered under Downloads. */
    schematicUrl?: string;
    media?: Snippet;
    frontierChart?: Snippet;
    variants?: Snippet;
    collectionHref?: string;
    /** The Add to collection picker, enhancing the More menu's link to `collectionHref`. */
    collections?: Snippet;
    favourite?: Snippet;
    holderCollectionHref?: string;
    holderCollections?: Snippet;
    /** When Minecraft releases came out, marked on the chart of a long history. */
    releases?: { label: string; date: string }[];
    /** Never rendered. Astro's type check passes two or more named slots as `children`. */
    children?: Snippet;
  };
  // eslint-disable-next-line svelte/no-unused-props -- `children` exists only for Astro's type check.
  let {
    record,
    requestedScope,
    follow,
    schematicUrl,
    media,
    frontierChart,
    variants,
    collectionHref,
    collections,
    favourite,
    holderCollectionHref,
    holderCollections,
    releases = [],
  }: Props = $props();
  const gapsByBuild = $derived(groupBy(record.gaps ?? [], (gap) => gap.build_id));
  const missing = (buildId: number): string[] =>
    (gapsByBuild[buildId] ?? []).map((gap) => recordFactLabel(gap.field));
  const measurements = $derived(recordMeasurements(record));
  const frontier = $derived(record.frontier != null);
  const shared = $derived(record.holder_builds.length > 1);
  const firstHolderGap = $derived(
    record.gaps?.find((gap) => record.holder_builds.some((holder) => holder.id === gap.build_id)),
  );
  const contenders = $derived(record.contender_builds ?? []);
  const tied = $derived(record.tied_builds ?? []);
  const retiredAt = $derived(record.retired_at ?? null);
  const noHolders = $derived(
    record.release
      ? m.recordNoHoldersIn({ release: releaseNumber(record.release) })
      : m.recordNoHolders(),
  );
  const history = $derived(record.criterion === "first" || frontier ? [] : (record.history ?? []));
  const pastHolders = $derived(
    new Set(history.filter((period) => period.held_until != null).flatMap((p) => p.build_ids)).size,
  );
  const breadcrumbs = $derived({
    label: m.navBreadcrumbs(),
    items: [
      {
        label: m.recordsInEdition({ edition: editionLabel(record.edition) }),
        href: recordsRoute(record.edition).href(),
      },
      ...(record.contenders
        ? [
            {
              label: categoryName(record.contenders),
              href: categoryRecordsHref(record.contenders),
            },
          ]
        : []),
      { label: record.catalogue_name.formal.first_line },
    ],
  });
  // The category's tags and when Squid last republished the record; both are reference, so
  // they close the page. The category's builds are linked from the contenders when there are
  // any, and from here otherwise.
  const facts = $derived([
    ...(record.contenders && contenders.length === 0
      ? [
          {
            term: m.catalogueCategoryLinks(),
            value: [
              {
                text: m.catalogueCategoryBuilds(),
                href: contendersHref(record.contenders, record.release),
              },
            ],
          },
        ]
      : []),
    ...((record.tag_links ?? []).length > 0
      ? [
          {
            term: m.recordCategoryTags(),
            value: tagListParts(
              (record.tag_links ?? []).map((tag) => tag.name),
              record.tag_links,
            ),
          },
        ]
      : []),
    ...(record.changed_at == null
      ? []
      : [
          {
            term: m.recordUpdated(),
            value:
              record.refresh_pending === true
                ? m.recordUpdatedPending({ date: record.changed_at })
                : m.catalogueDate({ date: record.changed_at }),
          },
        ]),
  ]);
  // Most records have no past holders, and a strip saying so is noise.
  const related = $derived(
    pastHolders > 0
      ? [
          {
            label: m.recordRelatedPastHolders({ count: pastHolders }),
            count: String(pastHolders),
            href: "#record-history",
            icon: History,
          },
        ]
      : [],
  );
  const lastPeriod = $derived(record.history?.at(-1));
  const lastNames = $derived(
    lastPeriod?.build_ids.map((id) => {
      const holder = lastPeriod.holders?.find((build) => build.build_id === id);
      return holder ? buildName(holder) : m.recordHistoryBuild({ id });
    }) ?? [],
  );
  // A scope is all-time or one release. Switching criterion keeps the scope; the version menu
  // stays on this criterion, so each switch changes one thing.
  const version = $derived(record.release?.version_id ?? null);
  const scoped = (link: { record_id: number; catalogue_name: CatalogueName }, scope: string) =>
    recordHref(
      {
        record_id: link.record_id,
        catalogue_name: link.catalogue_name,
        edition: record.edition,
      },
      { edition: record.edition, scope },
    );
  const criterionTabs = $derived(
    (record.criteria ?? [])
      .toSorted(
        (a, b) => CRITERION_COLUMNS.indexOf(a.criterion) - CRITERION_COLUMNS.indexOf(b.criterion),
      )
      .map((tab) => ({
        label: recordCriterionLabel(tab.criterion),
        href: scoped(
          tab,
          requestedScope ?? (record.release == null ? "all_time" : releaseNumber(record.release)),
        ),
        current: tab.record_id === record.record_id,
      })),
  );
  const runs = $derived(record.releases ?? []);
  // One run only says which releases the record covers, which the scope picker lists anyway.
  const runsDiffer = $derived(runs.length > 1 && !frontier);
  // All-time leads, then every release the record is ranked at, newest first.
  const versions = $derived([
    {
      label: versionScopeLabel("all_time"),
      href: scoped(record, "all_time"),
      current: version === null,
    },
    ...runs
      .flatMap((run) => run.releases)
      .map((release) => ({
        label: releaseNumber(release),
        href: scoped(record, releaseNumber(release)),
        current: release.version_id === version,
      })),
  ]);
  const runColumns: DataTableColumn<ReleaseRun>[] = $derived([
    {
      id: "releases",
      header: m.recordVersionScope(),
      value: (run) => releaseRangeText(run.span),
    },
    {
      id: "holders",
      header: m.storyRecordHolders(),
      value: (run) => formatList((run.holders ?? []).map(buildTitle)),
    },
    {
      id: "measurement",
      header: m.recordMeasurement(),
      value: (run) => {
        const [headline] = recordMeasurements({
          criterion: record.criterion,
          metrics: run.metrics,
        });
        return headline === undefined ? "" : valueText(headline.value);
      },
    },
  ]);
</script>

{#snippet scopePicker()}
  {#if versions.length > 1}
    <Picker
      label={m.recordVersionScope()}
      trigger={{ label: versions.find(({ current }) => current)?.label ?? "", size: "sm" }}
      labels={{ search: m.recordsScopeSearch(), empty: m.recordsScopeEmpty() }}
      items={versions}
    />
  {:else if record.release}
    <Text as="span" tone="muted">{releaseNumber(record.release)}</Text>
  {/if}
{/snippet}

<Layout pattern="stack" gap="xl">
  <PageHeader
    title={record.catalogue_name.formal.first_line}
    description={record.catalogue_name.formal.second_line ?? undefined}
    {breadcrumbs}
    related={related.length > 0 ? { label: m.recordRelated(), items: related } : undefined}
    pinActions
  >
    {#snippet position()}<ListPosition />{/snippet}
    {#snippet meta()}
      {@render variants?.()}
      {#if retiredAt !== null}
        <Text as="span" tone="muted"
          >{lastNames.length > 0
            ? m.recordLastHeld({
                holders: formatList(lastNames),
                date: lastPeriod?.held_until ?? retiredAt,
              })
            : m.recordRetired()}</Text
        >
      {/if}
      <!-- With criterion tabs, the scope sits at their end instead: both pick the view. -->
      {#if criterionTabs.length <= 1}{@render scopePicker()}{/if}
    {/snippet}
    {#snippet actions()}
      {#if follow !== undefined}<FollowRecord {follow} />{/if}
      <Menu
        nojs
        label={m.catalogueMore()}
        trigger={{ label: m.catalogueMore(), icon: Ellipsis, iconOnly: true, variant: "quiet" }}
        items={[
          ...(collectionHref !== undefined
            ? [
                {
                  label: m.collectionsAddAction(),
                  href: collectionHref,
                  icon: ListPlus,
                  hotkey: "c",
                },
              ]
            : []),
          { label: m.recordReport(), href: recordReportHref(record), icon: Flag, formDialog: true },
        ]}
      />
      {@render collections?.()}
    {/snippet}
  </PageHeader>
  {#if criterionTabs.length > 1}
    <!-- Another criterion of the category keeps the place in the listing. -->
    <div data-same-item>
      <Tabs label={m.recordCriteria()} items={criterionTabs} end={scopePicker} />
    </div>
  {/if}
  {#if retiredAt === null}
    {#if frontier}
      <RecordFrontier {record} chart={frontierChart} />
    {:else if shared}
      <Section
        title={m.recordCoHolders()}
        description={firstHolderGap
          ? m.recordCoHoldersMissing({ field: recordFactLabel(firstHolderGap.field) })
          : m.recordCoHoldersDescription()}
      >
        <Layout pattern="stack" gap="lg">
          <StatGroup layout="inline" size="lg" lead items={measurements} />
          <Layout as="ul" pattern="grid">
            {#each record.holder_builds as build, index (build.id)}
              <BuildCard {build} as="li" priority={index === 0} missingFacts={missing(build.id)} />
            {/each}
          </Layout>
        </Layout>
      </Section>
    {:else if record.holder}
      {@const holder = record.holder}
      <!-- An expandable door's page opens at the size it holds this record at. -->
      {@const holderOpening =
        holder.scaling?.kind === "expandable"
          ? openingSides(record.contenders?.opening ?? "")
          : null}
      <BuildOverview build={holder} {media} {measurements}>
        {#snippet intro()}
          <Layout pattern="stack" gap="xs">
            <!-- The actions wrap under the name when they would squeeze it. -->
            <Layout pattern="split" justify="between" align="start" gap="md" wrap>
              <Heading level={2} class="min-w-0 grow basis-48">
                <Link href={buildHref(holder.id, holderOpening)} variant="standalone"
                  ><BuildLabel build={holder} /></Link
                >
              </Heading>
              <Layout pattern="cluster" align="center" gap="sm" class="shrink-0">
                <BuildActions
                  build={holder}
                  {favourite}
                  collectionHref={holderCollectionHref}
                  collections={holderCollections}
                />
              </Layout>
            </Layout>
            {#if holder.creators.length > 0}<CreatorLinks creators={holder.creators} />{/if}
            <!-- A "first" record's date is its measurement, already shown. -->
            {#if record.holder_since != null && record.criterion !== "first"}
              <Text size="sm" tone="muted">{m.recordSince({ date: record.holder_since })}</Text>
            {/if}
            {#if holder.original_message_url}
              <Text size="sm"
                ><Link href={holder.original_message_url} externalLabel={m.catalogueExternal()}
                  >{m.buildOriginalMessage()}</Link
                ></Text
              >
            {/if}
          </Layout>
        {/snippet}
      </BuildOverview>
      <BuildReference build={holder} {schematicUrl} />
    {:else}
      <EmptyState title={noHolders} />
    {/if}
  {/if}
  {#if !frontier && tied.length > 0}
    <Section title={m.recordTied()} description={m.recordTiedDescription()}>
      <List>
        {#each tied as build (build.id)}
          <BuildRow {build} />
        {/each}
      </List>
    </Section>
  {/if}
  {#if contenders.length > 0}
    <Section title={m.recordContenders()} description={m.recordContendersDescription()}>
      {#snippet actions()}
        {#if record.contenders}
          <Text as="span" size="sm"
            ><Link href={contendersHref(record.contenders, record.release)}
              >{m.catalogueCategoryBuilds()}</Link
            ></Text
          >
        {/if}
      {/snippet}
      <List>
        {#each contenders as build (build.id)}
          <BuildRow {build} missingFacts={missing(build.id)} />
        {/each}
      </List>
    </Section>
  {/if}
  {#if (record.spans ?? []).length > 0}
    <Section title={m.recordsSpans()}>
      <List>
        {#each record.spans ?? [] as span (span.record_id)}
          <ListItem
            title={span.catalogue_name.inline}
            href={spanDestination({ ...span, edition: record.edition }).href()}
            density="compact"
          />
        {/each}
      </List>
    </Section>
  {/if}
  {#if record.opening_regions}
    <OpeningRegions regions={record.opening_regions} current={record.contenders?.opening} />
  {/if}
  {#if runsDiffer}
    <Section title={m.recordByRelease()}>
      <DataTable
        caption={m.recordByRelease()}
        captionHidden
        columns={runColumns}
        rows={runs}
        getRowId={(run) => String(run.releases[0]?.version_id)}
        labels={tableLabels()}
      >
        {#snippet cell(run, column)}
          {#if column.id === "holders"}
            <!-- One holder per line, since most runs have exactly one. -->
            <Layout pattern="stack" gap="xs">
              {#each run.holders ?? [] as holder (holder.build_id)}
                <Link
                  href={buildHref(holder.build_id)}
                  hoverCard={linkPreview.build(holder.build_id)}
                  ><BuildLabel build={holderBuild(holder)} subtitle={false} hint /></Link
                >
              {/each}
            </Layout>
          {:else}
            {column.value(run)}
          {/if}
        {/snippet}
      </DataTable>
    </Section>
  {/if}
  {#if history.length > 0}
    <Section id="record-history" title={m.recordHistory()}>
      {#if pastHolders >= CHARTED_HOLDERS}
        <RecordHistoryChart {history} criterion={record.criterion} {releases} />
      {/if}
      <HolderTimeline {history} criterion={record.criterion} label={m.recordHistory()} />
    </Section>
  {/if}
  {#if facts.length > 0}
    <DescriptionList layout="inline" size="sm" items={facts} />
  {/if}
</Layout>
