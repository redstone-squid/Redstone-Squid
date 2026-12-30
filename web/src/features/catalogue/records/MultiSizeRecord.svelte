<script lang="ts">
  import { sortBy } from "es-toolkit";
  import type { PublicMultiSizeRecord } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import DescriptionList from "@/ui/data/DescriptionList.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { tagListParts } from "@/features/catalogue/links";
  import { editionLabel, releaseNumber } from "@/features/catalogue/releases";
  import { describeRegion } from "./door-regions";
  import DoorSizeTable from "./DoorSizeTable.svelte";
  import { recordsRoute } from "./records-route";
  import UnsettledDoors from "./UnsettledDoors.svelte";

  /**
   * The page of a smallest-door record over many sizes, such as every 3 high door: each range of
   * sizes, the door that wins it and that door's volume there.
   */
  let { record }: { record: PublicMultiSizeRecord } = $props();
  const builds = $derived(new Map(record.openings.builds.map((build) => [build.id, build])));
  const rows = $derived(
    sortBy(record.openings.regions, [
      ({ region }) => region.domain.origin[0],
      ({ region }) => region.domain.origin[1],
    ]).map(({ region, volume }, index) => {
      const { opening, limits } = describeRegion(region, record.span.shape);
      return {
        id: String(index),
        sizes: opening,
        limits,
        volume,
        holders: (region.ranking.holder_ids ?? []).flatMap((id) => builds.get(id) ?? []),
      };
    }),
  );
  const facts = $derived([
    ...(record.tag_links.length > 0
      ? [
          {
            term: m.recordCategoryTags(),
            value: tagListParts(
              record.tag_links.map((tag) => tag.name),
              record.tag_links,
            ),
          },
        ]
      : []),
    { term: m.recordUpdated(), value: m.catalogueDate({ date: record.changed_at }) },
  ]);
</script>

<Layout pattern="stack" gap="xl">
  <PageHeader
    title={record.catalogue_name.formal.first_line}
    description={record.catalogue_name.formal.second_line ?? undefined}
    breadcrumbs={{
      label: m.navBreadcrumbs(),
      items: [
        {
          label: m.recordsInEdition({ edition: editionLabel(record.edition) }),
          href: recordsRoute(record.edition).href(),
        },
        { label: record.catalogue_name.formal.first_line },
      ],
    }}
  >
    {#snippet meta()}
      {#if record.release}
        <Text as="span" tone="muted">{releaseNumber(record.release)}</Text>
      {/if}
      {#if record.retired}
        <Text as="span" tone="muted">{m.recordRetired()}</Text>
      {/if}
    {/snippet}
  </PageHeader>
  <Section title={m.recordsBySize()}>
    {#if builds.size > 0}
      <DoorSizeTable {rows} caption={record.catalogue_name.inline} />
    {:else}
      <EmptyState title={m.recordsRegionNoHolder()} />
    {/if}
    <UnsettledDoors builds={record.openings.unsettled ?? []} />
  </Section>
  <DescriptionList layout="inline" size="sm" items={facts} />
</Layout>
