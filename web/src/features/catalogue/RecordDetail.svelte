<script lang="ts">
  import { groupBy } from "es-toolkit";
  import type { Snippet } from "svelte";
  import type { FrontierPoint, RecordView } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
  import { localizePath } from "@/locales/locale";
  import * as m from "@/locales/messages.gen";
  import {
    buildKindLabel,
    recordCriterionLabel,
    recordFactLabel,
    versionScopeLabel,
  } from "@/locales/vocabulary.gen";
  import DataTable from "@/ui/table/DataTable.svelte";
  import type { DataTableColumn } from "@/ui/table/types";
  import Link from "@/ui/content/Link.svelte";
  import MetaList from "@/ui/content/MetaList.svelte";
  import Text from "@/ui/content/Text.svelte";
  import List from "@/ui/data/List.svelte";
  import StatGroup from "@/ui/data/StatGroup.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Tabs from "@/ui/navigation/Tabs.svelte";
  import Picker from "@/ui/overlays/Picker.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import BuildCard from "./BuildCard.svelte";
  import BuildRow from "./BuildRow.svelte";
  import FeaturedBuild from "./FeaturedBuild.svelte";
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
    releaseNumber,
    tableLabels,
    timingMethods,
  } from "./presentation";
  import { CRITERION_COLUMNS, releaseStandingsPath } from "./records-route";

  /**
   * A record's page: the number that decides it and its holder, the builds tied with it,
   * the builds that could take it once their missing facts are known, and who held it
   * before, and for a smallest door, who holds it at other opening sizes. Shared records show the first missing tiebreaker. Retired records show their history.
   * Other criteria at the same release appear as tabs under the title, beside a menu of the
   * releases this criterion is ranked at. `media` replaces a sole holder's preview, such as
   * with its hydrated gallery, and `frontierChart` replaces the static frontier chart, such as
   * with its hydrated one.
   */
  let {
    record,
    media,
    frontierChart,
  }: { record: RecordView; media?: Snippet; frontierChart?: Snippet } = $props();
  const kind = $derived(buildKindLabel(record.build_kind));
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
  const history = $derived(record.history ?? []);
  const lastPeriod = $derived(history.at(-1));
  const lastNames = $derived(
    lastPeriod?.build_ids.map((id) => {
      const holder = lastPeriod.holders?.find((build) => build.build_id === id);
      return holder ? buildName(holder) : m.recordHistoryBuild({ id });
    }) ?? [],
  );
  // Siblings span criteria and releases of one category. Criterion tabs stay at this record's
  // release and the version menu stays on its criterion, so each switch changes one thing.
  const related = $derived([
    { ...record, retired: retiredAt !== null, published: true, current: true },
    ...(record.siblings ?? []).map((sibling) => ({
      ...sibling,
      edition: record.edition,
      current: false,
    })),
  ]);
  const criterionTabs = $derived(
    related
      .filter((sibling) => (sibling.version_id ?? null) === (record.version_id ?? null))
      .toSorted(
        (a, b) => CRITERION_COLUMNS.indexOf(a.criterion) - CRITERION_COLUMNS.indexOf(b.criterion),
      )
      .map((sibling) => ({
        label: recordCriterionLabel(sibling.criterion),
        href: recordHref(sibling),
        current: sibling.current,
        disabled: !sibling.published,
      })),
  );
  // The API lists releases newest first; all-time leads. A record without a page is left out.
  const versions = $derived.by(() => {
    const published = related
      .filter((sibling) => sibling.criterion === record.criterion && sibling.published)
      .map((sibling) => ({
        version: sibling.version_id ?? null,
        label: sibling.release ?? versionScopeLabel("all_time"),
        href: recordHref(sibling),
        current: sibling.current,
      }));
    const coverage = record.release_coverage;
    if (!coverage)
      return published.toSorted((a, b) => Number(a.version != null) - Number(b.version != null));
    const legacy = new Map(published.map((entry) => [entry.version, entry]));
    const choices = coverage.releases.map((release) => {
      const version = release.version_id;
      const own = legacy.get(version);
      legacy.delete(version);
      return (
        own ?? {
          version,
          label: releaseNumber(release),
          href: localizePath(
            `${releaseStandingsPath(record.edition, version)}?title=${coverage.title_id}`,
          ),
          current: false,
        }
      );
    });
    const allTime = legacy.get(null);
    legacy.delete(null);
    return [...(allTime ? [allTime] : []), ...choices, ...legacy.values()];
  });
</script>

<Layout pattern="stack" gap="xl">
  <PageHeader
    title={record.catalogue_name.formal.first_line}
    description={record.catalogue_name.formal.second_line ?? undefined}
  >
    {#snippet meta()}
      {#if retiredAt !== null}
        <Text as="span" tone="muted"
          >{lastNames.length > 0
            ? m.recordLastHeld({
                holders: formatList(lastNames),
                date: lastPeriod?.held_until ?? retiredAt,
              })
            : m.recordNoHolders()}</Text
        >
      {/if}
      <!-- A release's name already starts with its edition. -->
      <MetaList
        items={record.release != null
          ? [kind, record.release]
          : [kind, editionLabel(record.edition), versionScopeLabel("all_time")]}
      />
      <Text as="span" size="sm" tone="muted">
        {record.last_checked_at != null
          ? m.recordLastChecked({ date: record.last_checked_at })
          : m.recordComputed({ date: record.computed_at })}
      </Text>
      {#if record.refresh_pending === true}
        <Text as="span" size="sm" tone="muted">{m.recordRefreshPending()}</Text>
      {/if}
    {/snippet}
  </PageHeader>
  {#if criterionTabs.length > 1 || versions.length > 1}
    <Layout pattern="cluster" gap="sm" justify="between" align="center">
      {#if criterionTabs.length > 1}
        <Tabs label={m.recordCriteria()} items={criterionTabs} />
      {/if}
      {#if versions.length > 1}
        <Picker
          label={m.recordVersionScope()}
          trigger={{ label: versions.find(({ current }) => current)?.label ?? "", size: "sm" }}
          labels={{ search: m.recordsScopeSearch(), empty: m.recordsScopeEmpty() }}
          items={versions}
        />
      {/if}
    </Layout>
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
              <Link href={buildHref(id)}>{m.recordHistoryBuild({ id })}</Link>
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
              <BuildCard
                {build}
                category={kind}
                as="li"
                priority={index === 0}
                missingFacts={missing(build.id)}
              />
            {/each}
          </Layout>
        </Layout>
      </Section>
    {:else if record.holder_builds[0]}
      <FeaturedBuild
        build={record.holder_builds[0]}
        {measurements}
        since={record.holder_since ?? null}
        {media}
      />
    {:else}
      <EmptyState title={m.recordNoHolders()} />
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
    <OpeningRegions regions={record.opening_regions} />
  {/if}
  {#if history.length > 0}
    <Section title={m.recordHistory()}>
      <HolderTimeline {history} criterion={record.criterion} label={m.recordHistory()} />
    </Section>
  {/if}
</Layout>
