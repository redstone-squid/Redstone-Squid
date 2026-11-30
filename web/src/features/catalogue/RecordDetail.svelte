<script lang="ts">
  import { groupBy } from "es-toolkit";
  import type { Snippet } from "svelte";
  import type { FrontierPoint, RecordCriterion, RecordView } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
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
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import BuildCard from "./BuildCard.svelte";
  import BuildRow from "./BuildRow.svelte";
  import FeaturedBuild from "./FeaturedBuild.svelte";
  import HolderTimeline from "./HolderTimeline.svelte";
  import {
    buildHref,
    buildName,
    metricValue,
    recordHref,
    recordMeasurements,
    tableLabels,
  } from "./presentation";

  /**
   * A record's page: the number that decides it and its holder, the builds tied with it,
   * the builds that could take it once their missing facts are known, and who held it
   * before. Shared records show the first missing tiebreaker. Retired records show their history.
   * Other criteria for the same category appear as tabs under the title. `media` replaces a
   * sole holder's preview, such as with its hydrated gallery.
   */
  let { record, media }: { record: RecordView; media?: Snippet } = $props();
  const kind = $derived(buildKindLabel(record.build_kind));
  const gapsByBuild = $derived(groupBy(record.gaps ?? [], (gap) => gap.build_id));
  const missing = (buildId: number): string[] =>
    (gapsByBuild[buildId] ?? []).map((gap) => recordFactLabel(gap.field));
  const measurements = $derived(recordMeasurements(record));
  const methods = $derived(
    record.build_kind === "extender"
      ? (["retraction", "extension", "retraction_reset", "extension_reset"] as const)
      : ([
          "opening",
          "opening_visible",
          "closing",
          "closing_visible",
          "opening_reset",
          "closing_reset",
        ] as const),
  );
  const frontierColumns: DataTableColumn<FrontierPoint>[] = $derived([
    {
      id: "volume",
      header: m.catalogueVolume(),
      value: (point) => metricValue(point.volume, "blocks"),
      numeric: true,
    },
    ...methods.map((method, i) => ({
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
  const criteria: RecordCriterion[] = [
    "first",
    "fastest",
    "smallest",
    "fastest_smallest",
    "smallest_fastest",
    "frontier",
  ];
  const tabLabel = (criterion: RecordCriterion, scope: RecordView["version_scope"]) =>
    scope === "up_to_date"
      ? m.recordSiblingLabel({
          criterion: recordCriterionLabel(criterion),
          scope: versionScopeLabel(scope),
        })
      : recordCriterionLabel(criterion);
  const siblings = $derived(
    [
      { ...record, retired: retiredAt !== null, published: true, current: true },
      ...(record.siblings ?? []).map((sibling) => ({ ...sibling, current: false })),
    ]
      .toSorted((a, b) => {
        const byCriterion = criteria.indexOf(a.criterion) - criteria.indexOf(b.criterion);
        const current = (scope: string) => Number(scope === "up_to_date");
        return byCriterion === 0
          ? current(a.version_scope) - current(b.version_scope)
          : byCriterion;
      })
      .map((sibling) => ({
        label: tabLabel(sibling.criterion, sibling.version_scope),
        href: recordHref(sibling),
        current: sibling.current,
        disabled: !sibling.published,
      })),
  );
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
      <MetaList items={[kind, versionScopeLabel(record.version_scope)]} />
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
  {#if siblings.length > 1}
    <Tabs label={m.recordSiblings()} items={siblings} />
  {/if}
  {#if retiredAt === null}
    {#if record.frontier}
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
  {#if history.length > 0}
    <Section title={m.recordHistory()}>
      <HolderTimeline {history} criterion={record.criterion} label={m.recordHistory()} />
    </Section>
  {/if}
</Layout>
