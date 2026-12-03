<script lang="ts">
  import type { RecordSeries, SeriesRecord } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Timestamp from "@/ui/content/Timestamp.svelte";
  import Card from "@/ui/data/Card.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import BuildPreview from "./BuildPreview.svelte";
  import { doorOpeningName } from "./door-size";
  import {
    buildHref,
    buildName,
    holderBuild,
    recordHref,
    recordMeasurements,
  } from "./presentation";
  import RecordHolder from "./RecordHolder.svelte";

  /**
   * One criterion's records grouped into series: a section per pattern and restrictions, with a
   * card per size, smallest first, filling rows left to right. The section names what the cards
   * share, so each card only says its size, deciding value and holders. The holder's preview
   * links to the build; the rest of the card links to the record.
   */
  type Props = { series: RecordSeries[] };
  let { series }: Props = $props();

  // A record without a door opening or extender length falls back to its full name.
  const sizeLabel = ({ door_opening: opening, length, catalogue_name }: SeriesRecord) => {
    if (opening != null) return doorOpeningName(opening.width, opening.height, opening.depth);
    if (length != null) return m.recordsSeriesLength({ length });
    return catalogue_name.inline;
  };
</script>

<Layout pattern="stack" gap="xl">
  {#each series as group (`${String(group.version_id)}:${group.series_key}`)}
    <Section
      title={group.catalogue_name.formal.first_line}
      description={group.catalogue_name.formal.second_line ?? undefined}
    >
      <!-- Two columns on a phone, so a long series isn't a column of large cards. -->
      <Layout as="ul" pattern="grid" min="tile-pair">
        {#each group.records as record (record.record_id)}
          {@const holder = record.holders[0]}
          {@const value = recordMeasurements(record)[0]?.value}
          <Card
            as="li"
            title={sizeLabel(record)}
            href={recordHref({ ...record, edition: group.edition })}
            padding="sm"
          >
            {#snippet media()}
              {#if holder !== undefined}
                <!-- Raised above the card's stretched record link. -->
                <Link
                  href={buildHref(holder.build_id)}
                  class="relative z-sticky block"
                  aria-label={buildName(holder)}
                  title={buildName(holder)}
                >
                  <BuildPreview build={holderBuild(holder)} thumbnail="wide" class="w-full" />
                </Link>
              {/if}
            {/snippet}
            {#if value !== undefined}
              <Text weight="semibold" numeric
                >{#if typeof value === "object"}<Timestamp {...value} />{:else}{value}{/if}</Text
              >
            {/if}
            {#if record.holders.length > 0}
              <RecordHolder holders={record.holders.map(holderBuild)} linked={false} />
            {:else}
              <Text size="sm" tone="muted">{m.recordNoneYet()}</Text>
            {/if}
            {#if record.holder_since !== null}
              <Text size="xs" tone="muted">{m.recordSince({ date: record.holder_since })}</Text>
            {/if}
          </Card>
        {/each}
      </Layout>
    </Section>
  {/each}
</Layout>
