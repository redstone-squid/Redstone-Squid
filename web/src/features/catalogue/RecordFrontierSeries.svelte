<script lang="ts">
  import type { BuildKind, SeriesRecord } from "@/generated/types.gen";
  import { timeUnit } from "@/locales/durations";
  import * as m from "@/locales/messages.gen";
  import Heading from "@/ui/content/Heading.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Timestamp from "@/ui/content/Timestamp.svelte";
  import Card from "@/ui/data/Card.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import BuildPreview from "./BuildPreview.svelte";
  import CreatorLinks from "./CreatorLinks.svelte";
  import {
    buildHref,
    frontierTiebreak,
    holderBuild,
    metricValue,
    recordHref,
    seriesSizeLabel,
    timing,
  } from "./presentation";
  import type { Edition, RecordScope } from "./records-route";

  /**
   * A series of frontier records, one row per size listing every point from smallest to
   * fastest, so a row reads as that size's trade-off and the rows compare sizes. Each point's
   * card links to its first holder's build; the size links to the record and its full chart.
   */
  type Props = {
    records: SeriesRecord[];
    edition: Edition;
    kind: BuildKind;
    recordScope?: RecordScope;
  };
  let { records, edition, kind, recordScope }: Props = $props();
</script>

<Layout as="ul" pattern="stack" gap="lg">
  {#each records as record (record.record_id)}
    {@const points = record.frontier ?? []}
    <!-- Every point of a size shares a time unit, so their times read alike. -->
    {@const unit = timeUnit(points.flatMap((point) => point.timings[0] ?? []))}
    <Layout as="li" pattern="stack" gap="xs">
      <Heading level={3} size="sm">
        <Link href={recordHref({ ...record, edition }, recordScope)} variant="standalone"
          >{seriesSizeLabel(record)}</Link
        >
      </Heading>
      {#if points.length > 0}
        <Layout as="ol" pattern="grid" min="tile-pair" gap="xs">
          {#each points as point, index (index)}
            {@const holder = point.holders[0]}
            {@const time = timing(point.timings[0] ?? null, unit)}
            {@const tiebreak = frontierTiebreak(kind, point, points[index - 1]).text}
            <Card
              as="li"
              headingLevel={4}
              padding="sm"
              href={holder === undefined ? undefined : buildHref(holder.build_id)}
            >
              {#snippet title()}{point.volume === null
                  ? m.recordFrontierUnknownVolume()
                  : metricValue(point.volume, "blocks")}
                ·
                {#if typeof time === "object"}<Timestamp {...time} />{:else}{time}{/if}{/snippet}
              {#if tiebreak !== undefined}
                <Text size="xs" tone="muted">{tiebreak}</Text>
              {/if}
              {#if holder !== undefined}
                <Layout pattern="cluster" gap="xs" align="center" wrap={false}>
                  <BuildPreview
                    build={holderBuild(holder)}
                    thumbnail="square"
                    class="size-8 shrink-0 rounded-xs"
                  />
                  <Layout pattern="stack" gap="none">
                    <CreatorLinks as="span" size="xs" creators={holder.creators} />
                    {#if point.holders.length > 1}
                      <Text as="span" size="xs" tone="muted">
                        {m.recordMoreHolders({ count: point.holders.length - 1 })}
                      </Text>
                    {/if}
                  </Layout>
                </Layout>
              {/if}
            </Card>
          {/each}
        </Layout>
      {:else}
        <Text size="sm" tone="muted">{m.recordNoneYet()}</Text>
      {/if}
    </Layout>
  {/each}
</Layout>
