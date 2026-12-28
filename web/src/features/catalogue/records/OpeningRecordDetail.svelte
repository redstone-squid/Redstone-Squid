<script lang="ts">
  import { sortBy } from "es-toolkit";
  import type { OpeningRecordDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import DescriptionList from "@/ui/data/DescriptionList.svelte";
  import List from "@/ui/data/List.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import PageHeader from "@/ui/patterns/PageHeader.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import BuildCard from "@/features/catalogue/builds/BuildCard.svelte";
  import BuildRow from "@/features/catalogue/builds/BuildRow.svelte";
  import { volumeHere } from "@/features/catalogue/builds/door-sizes";
  import { categoryName, categoryRecordsHref } from "@/features/catalogue/filters/category-links";
  import { doorOpeningName, openingSides } from "@/features/catalogue/filters/door-opening";
  import { tagListParts } from "@/features/catalogue/links";
  import { editionLabel } from "@/features/catalogue/releases";
  import { versionScopeLabel } from "@/locales/vocabulary.gen";
  import FollowRecord, { type RecordFollow } from "./FollowRecord.svelte";
  import type { DoorSizeRow } from "./DoorSizeTable.svelte";
  import OtherSizes from "./OtherSizes.svelte";
  import { noHolderText, openingRecordHref } from "./presentation";
  import { recordsRoute, type RecordScope } from "./records-route";
  import UnsettledDoors from "./UnsettledDoors.svelte";

  /**
   * A door record at an opening Squid doesn't publish: who would hold it, who comes next, the
   * openings beside it, and the records over many sizes that include it. Without a
   * holder it says why. Following it makes Squid keep the record.
   */
  type Props = {
    record: OpeningRecordDetail;
    recordScope: RecordScope;
    /** Omitted for a numbered release, whose record can't be followed. */
    follow?: RecordFollow;
  };
  let { record, recordScope, follow }: Props = $props();
  const { edition } = $derived(record.category);
  const shared = $derived(record.holders.length > 1);
  const calculated = $derived(record.holders.some(({ scaling }) => scaling?.kind === "expandable"));
  /** This size among the ones beside it, or nothing when nobody holds those. */
  const sizes = $derived.by((): DoorSizeRow[] => {
    const around = record.neighbours ?? [];
    if (around.length === 0) return [];
    const rows = [record, ...around].flatMap((each) => {
      const sides = openingSides(each.category.opening ?? "");
      return sides === null ? [] : [{ each, sides }];
    });
    return sortBy(rows, [
      ({ sides }) => sides[0],
      ({ sides }) => sides[1],
      ({ sides }) => sides[2],
    ]).map(({ each, sides }) => {
      const volume = each.holders[0] === undefined ? null : volumeHere(each.holders[0]);
      return {
        id: sides.join("x"),
        sizes: doorOpeningName(...sides),
        href: openingRecordHref(each, recordScope),
        volume: volume === null ? null : { minimum: volume, maximum: volume },
        holders: each.holders,
        current: each === record,
      };
    });
  });
  const facts = $derived(
    (record.tag_links ?? []).length > 0
      ? [
          {
            term: m.recordCategoryTags(),
            value: tagListParts(
              (record.tag_links ?? []).map((tag) => tag.name),
              record.tag_links,
            ),
          },
        ]
      : [],
  );
</script>

<Layout pattern="stack" gap="xl">
  <PageHeader
    title={record.catalogue_name.formal.first_line}
    description={record.catalogue_name.formal.second_line ?? undefined}
    breadcrumbs={{
      label: m.navBreadcrumbs(),
      items: [
        {
          label: m.recordsInEdition({ edition: editionLabel(edition) }),
          href: recordsRoute(edition).href(),
        },
        { label: categoryName(record.category), href: categoryRecordsHref(record.category) },
        { label: record.catalogue_name.formal.first_line },
      ],
    }}
  >
    {#snippet meta()}
      {#if recordScope.scope !== "all_time"}
        <Text as="span" tone="muted"
          >{recordScope.scope === "up_to_date"
            ? versionScopeLabel(recordScope.scope)
            : recordScope.scope}</Text
        >
      {/if}
      <Text as="span" tone="muted"
        >{record.record_id === null
          ? follow === undefined
            ? m.recordOpeningUnsaved()
            : m.recordOpeningFollow()
          : m.recordOpeningPending()}</Text
      >
    {/snippet}
    {#snippet actions()}
      <!-- Squid can only keep a record some door might hold. -->
      {#if follow !== undefined && record.no_holder !== "no_door"}<FollowRecord {follow} />{/if}
    {/snippet}
  </PageHeader>
  {#if record.no_holder === null}
    <Section
      title={shared ? m.recordCoHolders() : m.recordHolders()}
      description={calculated ? m.recordOpeningCalculated() : undefined}
    >
      <Layout as="ul" pattern="grid">
        {#each record.holders as build, index (build.id)}
          <BuildCard {build} as="li" priority={index === 0} />
        {/each}
      </Layout>
    </Section>
  {:else}
    <Layout pattern="stack" gap="md">
      <EmptyState title={noHolderText(record.no_holder)} />
      <UnsettledDoors builds={record.unsettled ?? []} />
    </Layout>
  {/if}
  {#if (record.runners_up ?? []).length > 0}
    <Section title={m.recordRunnerUp()}>
      <List>
        {#each record.runners_up ?? [] as build (build.id)}
          <BuildRow {build} />
        {/each}
      </List>
    </Section>
  {/if}
  <OtherSizes rows={sizes} spans={record.spans ?? []} {edition} />
  {#if facts.length > 0}<DescriptionList layout="inline" size="sm" items={facts} />{/if}
</Layout>
