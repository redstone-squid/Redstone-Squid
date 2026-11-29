<script lang="ts">
  import Blocks from "@lucide/svelte/icons/blocks";
  import History from "@lucide/svelte/icons/history";
  import LayoutGrid from "@lucide/svelte/icons/layout-grid";
  import Table from "@lucide/svelte/icons/table";
  import Trophy from "@lucide/svelte/icons/trophy";
  import type { ComponentProps, Snippet } from "svelte";
  import type { CreatorStats, PublicBuildSummary } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import SeriesChart from "@/ui/chart/SeriesChart.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Avatar from "@/ui/data/Avatar.svelte";
  import Card from "@/ui/data/Card.svelte";
  import DescriptionList from "@/ui/data/DescriptionList.svelte";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Pagination from "@/ui/navigation/Pagination.svelte";
  import SegmentedControl from "@/ui/navigation/SegmentedControl.svelte";
  import ActiveFilters from "@/ui/patterns/ActiveFilters.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import RelatedLinks from "@/ui/patterns/RelatedLinks.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import SplitLayout from "@/ui/patterns/SplitLayout.svelte";
  import BuildCard from "./BuildCard.svelte";
  import BuildTable from "./BuildTable.svelte";
  import { creatorRoute, type CreatorView } from "./creator-route";
  import { categoryLabel, creatorHref, recordHref } from "./presentation";

  /**
   * The body shared by an account's profile and a credited name's page: the header, counts
   * that jump to the sections, a sidebar of activity and collaborators, the records held,
   * and one page of builds.
   *
   * The header's `media`, `meta`, `actions` and `notice` pass through to `PageHeader`.
   * `about` leads the sidebar; `intro` spans the content column above the records, for a
   * task the visitor asked for, such as a claim form. `buildsFilter` narrows the builds,
   * and its link removes the filter.
   */
  type Props = {
    url: URL;
    name: string;
    stats: CreatorStats;
    builds: { items: PublicBuildSummary[] };
    view: CreatorView;
    pagination: Omit<ComponentProps<typeof Pagination>, "labels">;
    media?: Snippet;
    meta?: Snippet;
    actions?: Snippet;
    notice?: Snippet;
    about?: Snippet;
    intro?: Snippet;
    buildsFilter?: { label: string; removeLabel: string; clearHref: string };
  };
  let {
    url,
    name,
    stats,
    builds,
    view,
    pagination,
    media,
    meta,
    actions,
    notice,
    about,
    intro,
    buildsFilter,
  }: Props = $props();

  const nav = $derived(creatorRoute.at(url));
  const pastRecords = $derived(Math.max(stats.records_ever - stats.records_held.length, 0));
  // Records beyond these sit in a disclosure, so a prolific holder's list stays short.
  const RECORDS_SHOWN = 6;
  // The chart summarizes every build, so later pages leave it out.
  const firstPage = $derived(Number(url.searchParams.get("page") ?? "1") <= 1);
  const years = $derived(stats.builds_by_year.toSorted((a, b) => a.year - b.year));

  // Every year from the first to the last, so a quiet year shows as a gap instead of vanishing.
  const yearPoints = $derived.by(() => {
    const counts = new Map(years.map(({ year, count }) => [year, count]));
    const first = years.at(0)?.year ?? 0;
    const span = (years.at(-1)?.year ?? first) - first + 1;
    return Array.from({ length: years.length === 0 ? 0 : span }, (_, index) => ({
      x: String(first + index),
      y: counts.get(first + index) ?? 0,
    }));
  });

  /** First and busiest years, and records ever held: what the counts above don't say. */
  const activity = $derived.by(() => {
    const records = { term: m.creatorRecordsEver(), value: String(stats.records_ever) };
    const [first] = years;
    if (first === undefined) return [records];
    // The earliest year wins a tie, as the first to reach that count.
    const busiest = years.reduce((best, year) => (year.count > best.count ? year : best));
    return [
      { term: m.creatorFirstYear(), value: String(first.year) },
      {
        term: m.creatorBusiestYear(),
        value: m.creatorBusiestYearValue({ year: String(busiest.year), count: busiest.count }),
      },
      records,
    ];
  });
  const pageLabels = {
    nav: m.navPagination(),
    previous: m.commonPrevious(),
    next: m.commonNext(),
  };
</script>

{#snippet recordTiles(records: CreatorStats["records_held"])}
  <Layout as="ul" pattern="grid" gap="sm">
    {#each records as record (record.id)}
      <Card
        as="li"
        padding="sm"
        title={record.catalogue_name.formal.first_line}
        href={recordHref({ record_id: record.id, catalogue_name: record.catalogue_name })}
      >
        {#if record.catalogue_name.formal.second_line}
          <Text size="sm" tone="muted">{record.catalogue_name.formal.second_line}</Text>
        {/if}
      </Card>
    {/each}
  </Layout>
{/snippet}

{#snippet sidebar()}
  <Layout pattern="stack" gap="lg">
    {@render about?.()}
    {#if years.length > 0 || stats.records_ever > 0}
      <Section title={m.creatorActivity()} surface>
        <DescriptionList size="sm" items={activity} />
      </Section>
    {/if}
    {#if stats.collaborators.length > 0}
      <Section title={m.creatorCollaborators()} surface>
        <Layout as="ul" pattern="stack" gap="sm">
          {#each stats.collaborators as person (person.account_id ?? person.name)}
            <Layout as="li" pattern="cluster" gap="xs" wrap={false}>
              <Avatar name={person.name} size="sm" />
              <Layout pattern="stack" gap="none">
                <Link href={creatorHref(person)} variant="standalone">{person.name}</Link>
                <Text size="sm" tone="muted"
                  >{m.creatorSharedBuilds({ count: person.shared_builds })}</Text
                >
              </Layout>
            </Layout>
          {/each}
        </Layout>
      </Section>
    {/if}
  </Layout>
{/snippet}

<Layout pattern="stack" gap="xl">
  <Layout pattern="stack" gap="md">
    <PageHeader title={name} {media} {meta} {actions} {notice} />
    <RelatedLinks
      label={m.creatorRelated()}
      items={[
        {
          label: m.creatorRelatedBuilds({ count: stats.build_count }),
          count: String(stats.build_count),
          href: "#builds",
          icon: Blocks,
        },
        {
          label: m.creatorRelatedRecords(),
          count: String(stats.records_held.length),
          href: "#records",
          icon: Trophy,
        },
        {
          label: m.creatorRelatedPast(),
          count: String(pastRecords),
          href: "#records-past",
          icon: History,
        },
      ]}
    />
  </Layout>
  <SplitLayout side="end" sidebarLabel={m.creatorDetails({ name })} {sidebar}>
    <Layout pattern="stack" gap="xl">
      {@render intro?.()}
      <Section id="records" title={m.creatorRecordsHeld()}>
        <Layout pattern="stack" gap="sm">
          {#if stats.records_held.length === 0}
            <EmptyState icon={Trophy} title={m.creatorRecordsNone()} />
          {:else}
            {@render recordTiles(stats.records_held.slice(0, RECORDS_SHOWN))}
            {#if stats.records_held.length > RECORDS_SHOWN}
              <Disclosure
                summary={m.creatorRecordsMore({
                  count: stats.records_held.length - RECORDS_SHOWN,
                })}
              >
                {@render recordTiles(stats.records_held.slice(RECORDS_SHOWN))}
              </Disclosure>
            {/if}
          {/if}
          <!-- Past records are only counted until the API lists them (api-gaps item 83). -->
          <Layout id="records-past">
            {#if pastRecords > 0}
              <Text size="sm" tone="muted">{m.creatorRecordsPast({ count: pastRecords })}</Text>
            {/if}
          </Layout>
        </Layout>
      </Section>

      <Section id="builds" title={m.navBuilds()}>
        {#snippet actions()}
          {#if builds.items.length > 0}
            <SegmentedControl
              label={m.creatorView()}
              items={[
                {
                  label: m.creatorViewCards(),
                  icon: LayoutGrid,
                  href: nav.update({ view: null }),
                  current: view === "cards",
                },
                {
                  label: m.creatorViewTable(),
                  icon: Table,
                  href: nav.update({ view: "table" }),
                  current: view === "table",
                },
              ]}
            />
          {/if}
        {/snippet}
        <Layout pattern="stack" gap="md">
          {#if buildsFilter !== undefined}
            <ActiveFilters
              items={[
                {
                  label: buildsFilter.label,
                  removeLabel: buildsFilter.removeLabel,
                  removeHref: buildsFilter.clearHref,
                },
              ]}
              clearHref={buildsFilter.clearHref}
              labels={{ region: m.creatorBuildsFilters(), clear: m.creatorNameFilterClear() }}
            />
          {/if}
          {#if builds.items.length === 0}
            <EmptyState icon={Blocks} title={m.creatorAccountBuildsEmpty()} />
          {:else}
            <Layout pattern="stack" gap="md">
              {#if years.length > 1 && firstPage && buildsFilter === undefined}
                <SeriesChart
                  title={m.creatorBuildsPerYear()}
                  description={m.creatorBuildsPerYearDescription()}
                  kind="bar"
                  height="sm"
                  x={{ type: "band", label: m.creatorYear() }}
                  y={{
                    label: m.navBuilds(),
                    // Counts are whole; hide the axis's in-between ticks.
                    format: (count) => (Number.isInteger(count) ? String(count) : ""),
                  }}
                  series={[{ id: "builds", label: m.navBuilds(), tone: 1, points: yearPoints }]}
                  labels={{ showData: m.catalogueShowData() }}
                />
              {/if}
              {#if view === "table"}
                <BuildTable
                  builds={builds.items}
                  caption={m.creatorBuildsTable({ name })}
                  captionHidden
                />
              {:else}
                <Layout as="ul" pattern="grid">
                  {#each builds.items as build (build.id)}
                    <BuildCard {build} category={categoryLabel(build.category)} as="li" />
                  {/each}
                </Layout>
              {/if}
              <Pagination {...pagination} labels={pageLabels} />
            </Layout>
          {/if}
        </Layout>
      </Section>
    </Layout>
  </SplitLayout>
</Layout>
