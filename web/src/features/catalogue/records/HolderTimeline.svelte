<script lang="ts">
  import type { RecordCriterion, RecordHolderPeriod } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Timeline from "@/ui/data/Timeline.svelte";
  import { buildHref, buildName } from "@/features/catalogue/builds/presentation";
  import { HOLDER_LIMIT } from "./presentation";
  import { linkPreview } from "@/features/catalogue/links";
  import { recordMeasurements, valueText } from "@/features/catalogue/measurements";

  /**
   * Who held a record and when, newest first, with the number each holder set. A period
   * names its builds, one per line, when the API sends them and falls back to build numbers
   * otherwise. Builds past `HOLDER_LIMIT` are counted.
   */
  type Props = { history: RecordHolderPeriod[]; criterion: RecordCriterion; label: string };
  let { history, criterion, label }: Props = $props();
  const items = $derived(
    history.toReversed().map((period) => {
      const builds =
        period.holders?.map((holder) => ({ id: holder.build_id, label: buildName(holder) })) ??
        period.build_ids.map((id) => ({ id, label: m.recordHistoryBuild({ id }) }));
      const hidden = builds.length - HOLDER_LIMIT;
      const [headline] = recordMeasurements({ criterion, metrics: period.metrics });
      return {
        id: period.held_from,
        datetime: period.held_from,
        dateLabel:
          period.held_until == null
            ? m.recordHistorySince({ from: period.held_from })
            : m.recordHistoryRange({ from: period.held_from, until: period.held_until }),
        title: [
          ...builds.slice(0, HOLDER_LIMIT).map(({ id, label }) => ({
            label,
            href: buildHref(id),
            hoverCard: linkPreview.build(id),
          })),
          ...(hidden > 0 ? [{ label: m.recordMoreHolders({ count: hidden }) }] : []),
        ],
        description:
          headline === undefined
            ? undefined
            : m.recordHistoryMetric({ label: headline.label, value: valueText(headline.value) }),
        tone: period.held_until == null ? ("accent" as const) : undefined,
      };
    }),
  );
</script>

<Timeline {items} {label} />
