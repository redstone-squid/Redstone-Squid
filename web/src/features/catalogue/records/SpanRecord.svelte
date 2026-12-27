<script lang="ts">
  import { sortBy } from "es-toolkit";
  import type { DoorWinningRegion, PublicSpanRecord } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import DescriptionList from "@/ui/data/DescriptionList.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { tagListParts } from "@/features/catalogue/links";
  import { editionLabel, releaseNumber } from "@/features/catalogue/releases";
  import { describeSpanRegion } from "./door-regions";
  import RecordHolder from "./RecordHolder.svelte";
  import { recordsRoute } from "./records-route";
  import UnsettledDoors from "./UnsettledDoors.svelte";

  /**
   * The page of a smallest-door record over many sizes, such as every 3 high door: each range of
   * sizes, the door that wins it and that door's volume, as a formula when it grows.
   */
  let { record }: { record: PublicSpanRecord } = $props();
  const builds = $derived(new Map(record.openings.builds.map((build) => [build.id, build])));
  const regions = $derived(
    sortBy(record.openings.regions, [
      ({ domain }) => domain.origin[0],
      ({ domain }) => domain.origin[1],
    ]),
  );
  function volumes({ configurations }: DoorWinningRegion): string[] {
    const lines = configurations.flatMap(([buildId, branch]) => {
      if (branch === null) {
        const volume = builds.get(buildId)?.volume;
        return volume == null ? [] : [m.recordsSpanVolume({ volume: String(volume) })];
      }
      const formula = record.formulas.find(
        (candidate) => candidate.build_id === buildId && candidate.branch_index === branch,
      );
      if (formula?.volume == null) return [];
      const volume = m.recordsSpanVolume({ volume: formula.volume });
      return [
        formula.opening === null
          ? volume
          : m.recordsSpanFormula({ opening: formula.opening, volume }),
      ];
    });
    return [...new Set(lines)];
  }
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
  <Section title={m.recordsAcrossOpenings()}>
    {#if builds.size > 0}
      <List>
        {#each regions as region, index (index)}
          {@const { opening, limits } = describeSpanRegion(region, record.span.shape)}
          {@const holders = (region.resolution.holder_ids ?? []).flatMap(
            (id) => builds.get(id) ?? [],
          )}
          <ListItem title={opening} density="compact">
            {#if holders.length > 0}
              <RecordHolder {holders} />
            {:else}
              <Text size="sm" tone="muted">{m.recordsRegionNoHolder()}</Text>
            {/if}
            {#each [...volumes(region), ...limits] as line, position (position)}
              <Text size="sm" tone="muted">{line}</Text>
            {/each}
          </ListItem>
        {/each}
      </List>
    {:else}
      <EmptyState title={m.recordsRegionNoHolder()} />
    {/if}
    <UnsettledDoors builds={record.openings.unsettled ?? []} />
  </Section>
  <DescriptionList layout="inline" size="sm" items={facts} />
</Layout>
