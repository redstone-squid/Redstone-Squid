<script lang="ts">
  import type { CatalogueName, FormalHeading, PublicRecordSummary } from "@/generated/types.gen";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import RecordCards from "./RecordCards.svelte";
  import type { RecordScope } from "./records-route";

  /**
   * One criterion's records as cards, a series' sizes together under the pattern's name,
   * smallest first. A series with one record on the page needs no heading, so its card names
   * the whole category and sits in a grid with the other lone records. `names` rewords the
   * catalogue's names.
   */
  type Props = {
    records: PublicRecordSummary[];
    recordScope?: RecordScope;
    names?: (name: CatalogueName) => FormalHeading;
  };
  let { records, recordScope, names = (name) => name.formal }: Props = $props();

  // A run of series on the page: one with several sizes under its heading, or lone records.
  type Block = { series?: FormalHeading; records: PublicRecordSummary[] };

  const blocks = $derived(
    Map.groupBy(records, (record) => record.series_id)
      .values()
      .reduce<Block[]>((blocks, group) => {
        const last = blocks.at(-1);
        const [first] = group;
        if (group.length > 1 && first !== undefined)
          return [...blocks, { series: names(first.series_name), records: group }];
        if (last !== undefined && last.series === undefined) last.records.push(...group);
        else blocks.push({ records: [...group] });
        return blocks;
      }, []),
  );
</script>

<Layout pattern="stack" gap="xl">
  {#each blocks as block, index (block.records[0]?.record_id)}
    {#if block.series === undefined}
      <RecordCards records={block.records} {recordScope} {names} priority={index === 0} />
    {:else}
      <Section
        title={block.series.first_line}
        level={3}
        description={block.series.second_line ?? undefined}
      >
        <RecordCards
          records={block.records}
          {recordScope}
          sized
          headingLevel={4}
          priority={index === 0}
        />
      </Section>
    {/if}
  {/each}
</Layout>
