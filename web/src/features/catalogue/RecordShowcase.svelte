<script lang="ts">
  import type { PublicRecordSummary } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Card from "@/ui/data/Card.svelte";
  import Marquee from "@/ui/data/Marquee.svelte";
  import StatGroup from "@/ui/data/StatGroup.svelte";
  import BuildPreview from "./BuildPreview.svelte";
  import { doorOpeningName } from "./door-opening";
  import { holderBuild, recordHref, recordMeasurements } from "./presentation";
  import RecordHolder from "./RecordHolder.svelte";

  /**
   * Rows of door records, each card one opening's record: its holder's preview, the opening,
   * the volume, and its holders one per line. Records without an opening are left out, and so
   * are empty rows.
   */
  type Props = { rows: { title: string; records: PublicRecordSummary[] }[] };
  let { rows }: Props = $props();

  const cards = $derived(
    rows
      .map(({ title, records }) => ({
        title,
        items: records.flatMap((record) =>
          record.door_opening == null ? [] : [{ opening: record.door_opening, record }],
        ),
      }))
      .filter((row) => row.items.length > 0),
  );
</script>

<Marquee
  rows={cards}
  key={({ record }) => record.record_id}
  labels={{ pause: m.homeShowcasePause(), play: m.homeShowcasePlay() }}
>
  {#snippet item({ opening, record })}
    {@const [holder] = record.holders}
    <Card
      as="div"
      title={doorOpeningName(opening.width, opening.height, opening.depth)}
      href={recordHref(record)}
      headingLevel={4}
      padding="sm"
    >
      {#snippet media()}
        {#if holder}<BuildPreview build={holder} />{/if}
      {/snippet}
      <StatGroup layout="inline" items={recordMeasurements(record)} />
      <RecordHolder holders={record.holders.map(holderBuild)} linked={false} />
    </Card>
  {/snippet}
</Marquee>
