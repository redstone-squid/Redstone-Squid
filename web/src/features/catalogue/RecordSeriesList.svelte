<script lang="ts">
  import type { PublicBuildMention, RecordSeries, SeriesRecord } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Timestamp from "@/ui/content/Timestamp.svelte";
  import Card from "@/ui/data/Card.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import BuildPreview from "./BuildPreview.svelte";
  import {
    buildHref,
    buildName,
    HOLDER_LIMIT,
    holderBuild,
    recordHref,
    recordMeasurements,
    seriesSizeLabel,
  } from "./presentation";
  import RecordFrontierSeries from "./RecordFrontierSeries.svelte";
  import RecordHolder from "./RecordHolder.svelte";

  /**
   * One criterion's records grouped into series: a section per pattern and restrictions, with a
   * card per size, smallest first, filling rows left to right. The section names what the cards
   * share, so each card only says its size, deciding value and holder.
   *
   * A record shared by several builds gets a card per holder, up to `HOLDER_LIMIT` and then one
   * counting the rest, in a run outlined as one group that wraps with the grid. Each holder's
   * preview links to its build; the rest of every card links to the record. Frontier series
   * list their points instead, a row per size.
   */
  type Props = { series: RecordSeries[] };
  let { series }: Props = $props();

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
  {#each series as group (`${String(group.version_id)}:${group.series_key}`)}
    <Section
      title={group.catalogue_name.formal.first_line}
      description={group.catalogue_name.formal.second_line ?? undefined}
    >
      {#if group.records[0]?.criterion === "frontier"}
        <RecordFrontierSeries
          records={group.records}
          edition={group.edition}
          kind={group.build_kind}
        />
      {:else}
        <!-- Two columns on a phone, so a long series isn't a column of large cards. -->
        <Layout as="ul" pattern="grid" min="tile-pair">
          {#each group.records as record (record.record_id)}
            {@const value = recordMeasurements(record)[0]?.value}
            {#each slots(record) as slot (slot.key)}
              <Card
                as="li"
                run={slot.run}
                title={seriesSizeLabel(record)}
                href={recordHref({ ...record, edition: group.edition })}
                padding="sm"
              >
                {#snippet media()}
                  {#if slot.holder !== undefined}
                    <!-- Raised above the card's stretched record link. -->
                    <Link
                      href={buildHref(slot.holder.build_id)}
                      class="relative z-sticky block"
                      aria-label={buildName(holderBuild(slot.holder))}
                      title={buildName(holderBuild(slot.holder))}
                    >
                      <BuildPreview
                        build={holderBuild(slot.holder)}
                        thumbnail="wide"
                        class="w-full"
                      />
                    </Link>
                  {/if}
                {/snippet}
                {#if slot.more !== undefined}
                  <Text size="sm" tone="muted">{m.recordMoreHolders({ count: slot.more })}</Text>
                {:else if slot.run === "middle" || slot.run === "last"}
                  <!-- The run's first card already says the value, the count and since when. -->
                  <Text size="sm" tone="muted">{m.recordsSeriesShared()}</Text>
                  {#if slot.holder !== undefined}
                    <RecordHolder holders={[holderBuild(slot.holder)]} linked={false} />
                  {/if}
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
                  {#if slot.run === "first"}
                    <Text size="xs" tone="muted"
                      >{m.recordSharedCount({ count: record.holders.length })}</Text
                    >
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
