<script lang="ts">
  import { groupBy } from "es-toolkit";
  import type {
    MultiSizeHolding,
    Holding,
    RestrictionGroup,
    RecordHolderSummary,
  } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import BuildPreview from "@/features/catalogue/builds/BuildPreview.svelte";
  import { buildTitle, holderBuild } from "@/features/catalogue/builds/presentation";
  import { describeRegion } from "./door-regions";
  import { heldNow } from "./held-records";
  import { recordHref, multiSizeDestination } from "./presentation";
  import { releaseNumber, releaseRangeText } from "@/features/catalogue/releases";
  import { linkPreview } from "@/features/catalogue/links";

  /**
   * Records in groups, whose records differ only in restrictions. A group of one
   * is one row. A larger one lists its records under when they were held: now, in older
   * releases, or formerly. With `holders`, as on a creator's page, each group shows the builds
   * holding it. `spans` come first: the sizes a door wins in records over many.
   */
  type Props = {
    groups: RestrictionGroup[];
    spans?: MultiSizeHolding[];
    holders?: RecordHolderSummary[];
  };
  let { groups, spans = [], holders }: Props = $props();
  /** The most ranges of sizes to list before linking to the rest. */
  const RANGE_LIMIT = 3;
  const holderById = $derived(new Map((holders ?? []).map((holder) => [holder.build_id, holder])));

  const standing = (title: Holding) =>
    heldNow(title)
      ? m.recordFamilyNow()
      : (title.releases ?? []).length > 0
        ? formatList((title.releases ?? []).map((range) => releaseRangeText(range)))
        : m.recordFormer();
  // Titles arrive ordered by standing, so each standing's titles are adjacent.
  const standings = (titles: Holding[]) =>
    Object.entries(groupBy(titles, standing)).map(([label, group]) => ({ label, titles: group }));
  const groupHolders = (group: RestrictionGroup) =>
    [...new Set(group.holdings.map((title) => title.build_id))].flatMap(
      (id) => holderById.get(id ?? -1) ?? [],
    );
</script>

<List>
  {#each spans as record (`span:${record.record_id}:${record.build_id}`)}
    {@const holder = holderById.get(record.build_id)}
    {#snippet thumbnail()}
      {#if holder}
        <BuildPreview build={holderBuild(holder)} thumbnail="square" class="size-10 rounded-xs" />
      {/if}
    {/snippet}
    {#snippet release()}{#if record.release}{releaseNumber(record.release)}{/if}{/snippet}
    <ListItem
      title={record.catalogue_name.inline}
      href={multiSizeDestination(record).href()}
      description={holder && buildTitle(holder)}
      leading={holder ? thumbnail : undefined}
      meta={record.release ? release : undefined}
    >
      {#each record.regions.slice(0, RANGE_LIMIT) as region, index (index)}
        {@const { opening, limits } = describeRegion(region, record.span.shape)}
        <Text size="sm" tone="muted">{[opening, ...limits].join(" · ")}</Text>
      {/each}
      {#if record.regions.length > RANGE_LIMIT}
        <Text size="sm" tone="muted"
          >{m.recordsSpanMore({ count: record.regions.length - RANGE_LIMIT })}</Text
        >
      {/if}
    </ListItem>
  {/each}
  {#each groups as group (`${group.name.inline}|${group.criterion}|${group.edition}`)}
    {@const shown = groupHolders(group)}
    {@const description = shown.length > 0 ? formatList(shown.map(buildTitle)) : undefined}
    {#snippet thumbnail()}
      {#if shown[0]}
        <BuildPreview build={holderBuild(shown[0])} thumbnail="square" class="size-10 rounded-xs" />
      {/if}
    {/snippet}
    {#if group.holdings.length === 1 && group.holdings[0]}
      {@const title = group.holdings[0]}
      {#snippet when()}
        {#if heldNow(title) && title.since != null}
          {m.recordSince({ date: title.since })}
        {:else if !heldNow(title) && title.since != null && title.until != null}
          {m.recordHeldRange({ from: title.since, until: title.until })}
        {:else if !heldNow(title)}
          {standing(title)}
        {/if}
      {/snippet}
      <ListItem
        title={title.catalogue_name.inline}
        href={recordHref(title)}
        {description}
        leading={shown.length > 0 ? thumbnail : undefined}
        meta={heldNow(title) && title.since == null ? undefined : when}
      />
    {:else}
      <ListItem
        title={group.name.inline}
        {description}
        leading={shown.length > 0 ? thumbnail : undefined}
      >
        <Layout pattern="stack" gap="2xs">
          {#each standings(group.holdings) as { label, titles } (label)}
            <Layout pattern="cluster" gap="xs" align="baseline" wrap={false}>
              <Text as="span" size="sm" tone="muted">{label}</Text>
              <Layout pattern="stack" gap="2xs">
                {#each titles as title (title.record_id)}
                  <Text as="span" size="sm"
                    ><Link href={recordHref(title)} hoverCard={linkPreview.record(title)}
                      >{title.catalogue_name.inline}</Link
                    ></Text
                  >
                {/each}
              </Layout>
            </Layout>
          {/each}
        </Layout>
      </ListItem>
    {/if}
  {/each}
</List>
