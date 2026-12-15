<script lang="ts">
  import Flag from "@lucide/svelte/icons/flag";
  import History from "@lucide/svelte/icons/history";
  import ListPlus from "@lucide/svelte/icons/list-plus";
  import Boxes from "@lucide/svelte/icons/boxes";
  import { groupBy } from "es-toolkit";
  import type { Snippet } from "svelte";
  import type { CatalogueName, FrontierPoint, RecordView, ReleaseRun } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import {
    recordCriterionLabel,
    recordFactLabel,
    versionScopeLabel,
  } from "@/locales/vocabulary.gen";
  import DataTable from "@/ui/table/DataTable.svelte";
  import type { DataTableColumn } from "@/ui/table/types";
  import Button from "@/ui/actions/Button.svelte";
  import Heading from "@/ui/content/Heading.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import DescriptionList from "@/ui/data/DescriptionList.svelte";
  import List from "@/ui/data/List.svelte";
  import StatGroup from "@/ui/data/StatGroup.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Tabs from "@/ui/navigation/Tabs.svelte";
  import Menu from "@/ui/overlays/Menu.svelte";
  import Picker from "@/ui/overlays/Picker.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import BuildCard from "./BuildCard.svelte";
  import BuildLabel from "./BuildLabel.svelte";
  import BuildOverview from "./BuildOverview.svelte";
  import BuildReference from "./BuildReference.svelte";
  import BuildRow from "./BuildRow.svelte";
  import CreatorLinks from "./CreatorLinks.svelte";
  import HolderTimeline from "./HolderTimeline.svelte";
  import OpeningRegions from "./OpeningRegions.svelte";
  import RecordFrontierChart from "./RecordFrontierChart.svelte";
  import {
    buildHref,
    buildName,
    editionLabel,
    metricValue,
    recordHref,
    recordMeasurements,
    recordReportHref,
    releaseNumber,
    releaseRangeText,
    tableLabels,
    tagListParts,
    timingMethods,
    valueText,
    linkPreview,
  } from "./presentation";
  import { categoryName, categoryRecordsHref, contendersHref } from "./category-links";
  import { CRITERION_COLUMNS, recordsRoute } from "./records-route";

  /**
   * A record's page: the number that decides it and its holder, the builds tied with it,
   * the builds that could take it once their missing facts are known, and who held it
   * before, and for a smallest door, who holds it at other opening sizes. A sole holder is
   * shown as fully as on its own page, less the actions that change it. Shared records show
   * the first missing tiebreaker. Retired records show their history.
   *
   * The page shows one scope, all-time or a release, picked under the title. Other criteria in
   * the same scope appear as tabs, and a table shows who holds it across each run of releases.
   * `media` replaces the sole holder's static gallery, and `frontierChart` the static frontier
   * chart, such as with hydrated ones. The More menu holds Add to collection, at
   * `collectionHref` until `collections` enhances it, and Report, a form for saying another
   * build should hold it.
   */
  type Props = {
    record: RecordView;
    requestedScope?: string;
    media?: Snippet;
    frontierChart?: Snippet;
    collectionHref?: string;
    /** The Add to collection picker, enhancing the More menu's link to `collectionHref`. */
    collections?: Snippet;
    /** Never rendered. Astro's type check passes two or more named slots as `children`. */
    children?: Snippet;
  };
  // eslint-disable-next-line svelte/no-unused-props -- `children` exists only for Astro's type check.
  let { record, requestedScope, media, frontierChart, collectionHref, collections }: Props =
    $props();
  const gapsByBuild = $derived(groupBy(record.gaps ?? [], (gap) => gap.build_id));
  const missing = (buildId: number): string[] =>
    (gapsByBuild[buildId] ?? []).map((gap) => recordFactLabel(gap.field));
  const measurements = $derived(recordMeasurements(record));
  const methods = $derived(timingMethods(record.build_kind));
  const frontierColumns: DataTableColumn<FrontierPoint>[] = $derived([
    {
      id: "volume",
      header: m.catalogueVolume(),
      value: (point) =>
        point.volume === null ? m.buildTimingUnknown() : metricValue(point.volume, "blocks"),
      numeric: true,
    },
    // Most builds lack most timings, so a timing no point has gets no column.
    ...methods
      .flatMap((method, i) =>
        record.frontier?.points?.some((point) => point.timings[i] != null) === true
          ? [{ method, i }]
          : [],
      )
      .map(({ method, i }) => ({
        id: method,
        header: recordFactLabel(method),
        numeric: true,
        value: (point: FrontierPoint) => {
          const ticks = point.timings[i];
          return ticks == null ? m.buildTimingUnknown() : metricValue(ticks, "game_ticks");
        },
      })),
    {
      id: "holders",
      header: m.storyRecordHolders(),
      value: (point) => point.holder_ids.join(", "),
    },
    { id: "ties", header: m.recordTied(), value: (point) => point.tied_ids.join(", ") },
  ]);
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
  const history = $derived(record.history ?? []);
  const pastHolders = $derived(
    new Set(history.filter((period) => period.held_until != null).flatMap((p) => p.build_ids)).size,
  );
  const breadcrumbs = $derived({
    label: m.catalogueCategoryLinks(),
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
  // they close the page.
  const facts = $derived([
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
  // Only links that lead somewhere: most records have no past holders.
  const related = $derived([
    ...(record.contenders
      ? [
          {
            label: m.catalogueCategoryBuilds(),
            href: contendersHref(record.contenders),
            icon: Boxes,
          },
        ]
      : []),
    ...(pastHolders > 0
      ? [
          {
            label: m.recordRelatedPastHolders({ count: pastHolders }),
            count: String(pastHolders),
            href: "#record-history",
            icon: History,
          },
        ]
      : []),
  ]);
  const lastPeriod = $derived(history.at(-1));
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
        href: scoped(tab, requestedScope ?? String(version ?? "all_time")),
        current: tab.record_id === record.record_id,
      })),
  );
  const runs = $derived(record.releases ?? []);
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
        href: scoped(record, String(release.version_id)),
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
      value: (run) => formatList((run.holders ?? []).map(buildName)),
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

<Layout pattern="stack" gap="xl">
  <PageHeader
    title={record.catalogue_name.formal.first_line}
    description={record.catalogue_name.formal.second_line ?? undefined}
    {breadcrumbs}
    related={related.length > 0 ? { label: m.recordRelated(), items: related } : undefined}
  >
    {#snippet meta()}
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
      <!-- The scope is part of what the page is about, so it sits with the title. -->
      {#if versions.length > 1}
        <Picker
          label={m.recordVersionScope()}
          trigger={{
            label: versions.find(({ current }) => current)?.label ?? "",
            size: "sm",
          }}
          labels={{ search: m.recordsScopeSearch(), empty: m.recordsScopeEmpty() }}
          items={versions}
        />
      {:else if record.release}
        <Text as="span" tone="muted">{releaseNumber(record.release)}</Text>
      {/if}
    {/snippet}
    {#snippet actions()}
      <Menu
        nojs
        label={m.catalogueMore()}
        trigger={{ label: m.catalogueMore() }}
        items={[
          ...(collectionHref !== undefined
            ? [{ label: m.collectionsAddAction(), href: collectionHref, icon: ListPlus }]
            : []),
          { label: m.recordReport(), href: recordReportHref(record), icon: Flag },
        ]}
      />
      {@render collections?.()}
    {/snippet}
  </PageHeader>
  {#if criterionTabs.length > 1}
    <Tabs label={m.recordCriteria()} items={criterionTabs} />
  {/if}
  {#if retiredAt === null}
    {#if record.frontier}
      {#if frontierChart}{@render frontierChart()}{:else}<RecordFrontierChart {record} />{/if}
      <DataTable
        caption={recordCriterionLabel("frontier")}
        columns={frontierColumns}
        rows={record.frontier.points ?? []}
        getRowId={(point) => String(point.volume)}
        labels={tableLabels()}
      >
        {#snippet cell(point, column)}
          {#if column.id === "holders" || column.id === "ties"}
            {#each column.id === "holders" ? point.holder_ids : point.tied_ids as id (id)}
              <Link href={buildHref(id)} hoverCard={linkPreview.build(id)}
                >{m.recordHistoryBuild({ id })}</Link
              >
            {/each}
          {:else}
            {column.value(point)}
          {/if}
        {/snippet}
      </DataTable>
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
      <BuildOverview build={holder} {media} {measurements}>
        {#snippet intro()}
          <Layout pattern="stack" gap="xs">
            <Heading level={2}>
              <Link href={buildHref(holder.id)} variant="standalone"
                ><BuildLabel build={holder} /></Link
              >
            </Heading>
            {#if holder.creators.length > 0}<CreatorLinks creators={holder.creators} />{/if}
            {#if record.holder_since != null}
              <Text size="sm" tone="muted">{m.recordSince({ date: record.holder_since })}</Text>
            {/if}
          </Layout>
          <!-- Favourites, edits and compatibility reports stay on the build's own page. -->
          <div><Button href={buildHref(holder.id)}>{m.buildView()}</Button></div>
        {/snippet}
      </BuildOverview>
      <BuildReference build={holder} />
    {:else}
      <EmptyState title={noHolders} />
    {/if}
  {/if}
  {#if !record.frontier && tied.length > 0}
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
      <List>
        {#each contenders as build (build.id)}
          <BuildRow {build} missingFacts={missing(build.id)} />
        {/each}
      </List>
    </Section>
  {/if}
  {#if record.opening_regions}
    <OpeningRegions regions={record.opening_regions} current={record.contenders?.opening} />
  {/if}
  {#if runs.length > 0}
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
                  hoverCard={linkPreview.build(holder.build_id)}>{buildName(holder)}</Link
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
      <HolderTimeline {history} criterion={record.criterion} label={m.recordHistory()} />
    </Section>
  {/if}
  {#if facts.length > 0}
    <DescriptionList layout="inline" size="sm" items={facts} />
  {/if}
</Layout>
