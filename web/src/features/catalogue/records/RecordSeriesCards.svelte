<script lang="ts">
  import type {
    CatalogueName,
    FormalHeading,
    PublicRecordSummary,
    MultiSizeRecordRef,
  } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { spanLabel } from "./door-regions";
  import { multiSizeDestination } from "./presentation";
  import RecordCards from "./RecordCards.svelte";
  import type { RecordScope } from "./records-route";

  /**
   * One criterion's records as cards, a series' sizes together under the pattern's name,
   * smallest first, after links to its records over many sizes. A series with one record on the
   * page and no such links needs no heading, so its card names the whole category and sits in a
   * grid with the other lone records. `names` rewords the catalogue's names.
   */
  type Props = {
    records: PublicRecordSummary[];
    recordScope?: RecordScope;
    /** Each series' records over many sizes, by series ID. */
    spans?: Record<string, MultiSizeRecordRef[]>;
    names?: (name: CatalogueName) => FormalHeading;
  };
  let { records, recordScope, spans = {}, names = (name) => name.formal }: Props = $props();

  // A run of series on the page: one with several sizes under its heading, or lone records.
  type Block = {
    series?: FormalHeading;
    spans?: MultiSizeRecordRef[];
    records: PublicRecordSummary[];
  };

  const blocks = $derived(
    Map.groupBy(records, (record) => record.series_id)
      .values()
      .reduce<Block[]>((blocks, group) => {
        const last = blocks.at(-1);
        const [first] = group;
        const wide = first === undefined ? [] : (spans[first.series_id] ?? []);
        if (first !== undefined && (group.length > 1 || wide.length > 0))
          return [...blocks, { series: names(first.series_name), spans: wide, records: group }];
        if (last !== undefined && last.series === undefined) last.records.push(...group);
        else blocks.push({ records: [...group] });
        return blocks;
      }, []),
  );
</script>

<Layout pattern="stack" gap="xl">
  {#each blocks as block, index (block.records[0]?.record_id)}
    {@const first = block.records[0]}
    {#if block.series === undefined}
      <RecordCards records={block.records} {recordScope} {names} priority={index === 0} />
    {:else}
      <Section
        title={block.series.first_line}
        level={3}
        description={block.series.second_line ?? undefined}
      >
        {#if block.spans !== undefined && block.spans.length > 0 && first !== undefined}
          <Layout pattern="cluster" gap="md">
            <Text as="span" size="sm" tone="muted">{m.recordsSpanSizes()}</Text>
            {#each block.spans as span (span.record_id)}
              <Text as="span" size="sm"
                ><Link href={multiSizeDestination({ ...span, edition: first.edition }).href()}
                  >{spanLabel(span.span)}</Link
                ></Text
              >
            {/each}
          </Layout>
        {/if}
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
