<script lang="ts">
  import type { RecordCategorySummary } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import Card from "@/ui/data/Card.svelte";
  import Marquee from "@/ui/data/Marquee.svelte";
  import StatGroup from "@/ui/data/StatGroup.svelte";
  import BuildPreview from "./BuildPreview.svelte";
  import { doorOpeningName } from "./door-size";
  import {
    buildName,
    HOLDER_LIMIT,
    holderBuild,
    recordHref,
    recordMeasurements,
  } from "./presentation";

  /**
   * Rows of door categories, each card the smallest record at one opening: its holder's
   * preview, the opening, the volume, and its holders one per line.
   * Categories without a smallest record or an opening are left out, and so are empty rows.
   */
  type Props = { rows: { title: string; categories: RecordCategorySummary[] }[] };
  let { rows }: Props = $props();

  const cards = $derived(
    rows
      .map(({ title, categories }) => ({
        title,
        items: categories.flatMap(({ door_opening: opening, records, edition }) => {
          const record = records.find((candidate) => candidate.criterion === "smallest");
          return opening == null || record === undefined ? [] : [{ opening, record, edition }];
        }),
      }))
      .filter((row) => row.items.length > 0),
  );
</script>

<Marquee
  rows={cards}
  key={({ record }) => record.record_id}
  labels={{ pause: m.homeShowcasePause(), play: m.homeShowcasePlay() }}
>
  {#snippet item({ opening, record, edition })}
    {@const [holder] = record.holders}
    <Card
      as="div"
      title={doorOpeningName(opening.width, opening.height, opening.depth)}
      href={recordHref({ ...record, edition })}
      headingLevel={4}
      padding="sm"
    >
      {#snippet media()}
        {#if holder}<BuildPreview build={holder} />{/if}
      {/snippet}
      <StatGroup layout="inline" items={recordMeasurements(record)} />
      {#each record.holders.slice(0, HOLDER_LIMIT) as shown (shown.build_id)}
        <Text size="sm" tone="muted" lines={1}>{buildName(holderBuild(shown))}</Text>
      {/each}
      {#if record.holders.length > HOLDER_LIMIT}
        <Text size="sm" tone="muted"
          >{m.recordMoreHolders({ count: record.holders.length - HOLDER_LIMIT })}</Text
        >
      {/if}
    </Card>
  {/snippet}
</Marquee>
