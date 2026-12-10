<script lang="ts">
  import type { PublicBuildMention, RecordSeries, SeriesRecord } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import Timestamp from "@/ui/content/Timestamp.svelte";
  import Card from "@/ui/data/Card.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import BuildPreview from "./BuildPreview.svelte";
  import {
    HOLDER_LIMIT,
    holderBuild,
    recordHref,
    recordMeasurements,
    seriesSizeLabel,
  } from "./presentation";
  import { recordCriterionLabel } from "@/locales/vocabulary.gen";
  import RecordFrontierSeries from "./RecordFrontierSeries.svelte";
  import type { RecordScope } from "./records-route";
  import RecordHolder from "./RecordHolder.svelte";

  /**
   * One criterion's records grouped into series: a section per pattern and restrictions, with a
   * card per size, smallest first, filling rows left to right. The section names what the cards
   * share, so each card only says its size, deciding value and holder.
   *
   * A record shared by several builds gets a full card per holder, up to `HOLDER_LIMIT` and then
   * one counting the rest, in an outlined run labelled "Shared" that wraps with the grid. Every card links
   * to its record, which leads on to the build. Frontier series list their points instead, a row
   * per size.
   */
  type Props = { series: RecordSeries[]; recordScope?: RecordScope };
  let { series, recordScope }: Props = $props();

  // A shared record's holders become a run of cards; a lone holder or none is one plain card.
  type Slot = {
    key: string;
    holder?: PublicBuildMention;
    more?: number;
    run?: "first" | "middle" | "last";
  };

  const slots = (record: SeriesRecord): Slot[] => {
    if (record.holders.length <= 1) return [{ key: "only", holder: record.holders[0] }];
    const hidden = record.holders.length - HOLDER_LIMIT;
    const run: Slot[] = [
      ...record.holders
        .slice(0, HOLDER_LIMIT)
        .map((holder) => ({ key: String(holder.build_id), holder })),
      ...(hidden > 0 ? [{ key: "more", more: hidden }] : []),
    ];
    return run.map((slot, index) => ({
      ...slot,
      run: index === 0 ? "first" : index === run.length - 1 ? "last" : "middle",
    }));
  };
</script>

<Layout pattern="stack" gap="xl">
  {#each series as group, groupIndex (`${String(group.release?.version_id)}:${String(group.series_id)}`)}
    {@const firstRecord = group.records[0]}
    <Section
      title={firstRecord
        ? m.recordsSeriesHeading({
            criterion: recordCriterionLabel(firstRecord.criterion),
            pattern: group.catalogue_name.formal.first_line,
          })
        : group.catalogue_name.formal.first_line}
      description={group.catalogue_name.formal.second_line ?? undefined}
    >
      {#if group.records[0]?.criterion === "frontier"}
        <RecordFrontierSeries
          records={group.records}
          edition={group.edition}
          kind={group.build_kind}
          {recordScope}
        />
      {:else}
        <!-- Two columns on a phone, so a long series isn't a column of large cards. The taller
             row gap leaves room for a shared run's label. -->
        <Layout as="ul" pattern="grid" min="tile-pair" rowGap="lg">
          {#each group.records as record, recordIndex (record.record_id)}
            {@const value = recordMeasurements(record)[0]?.value}
            {#each slots(record) as slot, slotIndex (slot.key)}
              <Card
                as="li"
                run={slot.run}
                runLabel={m.recordsSeriesShared()}
                title={seriesSizeLabel(record)}
                href={recordHref({ ...record, edition: group.edition }, recordScope)}
                padding="sm"
              >
                {#snippet media()}
                  {#if slot.holder !== undefined}
                    <BuildPreview
                      build={holderBuild(slot.holder)}
                      thumbnail="wide"
                      priority={groupIndex === 0 && recordIndex === 0 && slotIndex === 0}
                      class="w-full"
                    />
                  {/if}
                {/snippet}
                {#if slot.more !== undefined}
                  <Text size="sm" tone="muted">{m.recordMoreHolders({ count: slot.more })}</Text>
                {:else}
                  {#if value !== undefined}
                    <Text weight="semibold" numeric
                      >{#if typeof value === "object"}<Timestamp
                          {...value}
                        />{:else}{value}{/if}</Text
                    >
                  {/if}
                  {#if slot.holder !== undefined}
                    <RecordHolder holders={[holderBuild(slot.holder)]} linked={false} />
                  {:else}
                    <Text size="sm" tone="muted">{m.recordNoneYet()}</Text>
                  {/if}
                  {#if record.holder_since !== null}
                    <Text size="xs" tone="muted"
                      >{m.recordSince({ date: record.holder_since })}</Text
                    >
                  {/if}
                {/if}
              </Card>
            {/each}
          {/each}
        </Layout>
      {/if}
    </Section>
  {/each}
</Layout>
