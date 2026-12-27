<script lang="ts">
  import type { RecordCriterion, RecordHolderPeriod } from "@/generated/types.gen";
  import { TICKS_PER_SECOND, timeUnit } from "@/locales/durations";
  import { formatList } from "@/locales/format";
  import * as m from "@/locales/messages.gen";
  import Timeline from "@/ui/data/Timeline.svelte";
  import { buildHref, buildName } from "@/features/catalogue/builds/presentation";
  import { HOLDER_LIMIT } from "./presentation";
  import { linkPreview } from "@/features/catalogue/links";
  import { decidingMetrics, metricLabel, metricValue } from "@/features/catalogue/measurements";

  /**
   * Who held a record and when, newest first, with how far each holder moved it: "56 → 49
   * blocks", or just the number for the first. A holder is named by its creators, since its
   * build is usually named after the record itself. Without holders from the API it falls back
   * to build numbers. Builds past `HOLDER_LIMIT` are counted.
   */
  type Props = { history: RecordHolderPeriod[]; criterion: RecordCriterion; label: string };
  let { history, criterion, label }: Props = $props();

  /** The change in the first deciding metric that differs, which is what won the record. */
  function improvement(period: RecordHolderPeriod, previous?: RecordHolderPeriod) {
    const metrics = decidingMetrics({ criterion, metrics: period.metrics });
    const before = new Map(
      decidingMetrics({ criterion, metrics: previous?.metrics }).map((each) => [
        each.key,
        each.metric.value,
      ]),
    );
    const decisive =
      metrics.find(({ key, metric }) => before.has(key) && before.get(key) !== metric.value) ??
      metrics[0];
    if (decisive === undefined) return undefined;
    const { key, metric } = decisive;
    const [from, to] = [before.get(key), metric.value];
    if (metric.unit === "blocks" && typeof from === "number" && typeof to === "number")
      return from === to
        ? metricValue(to, "blocks")
        : m.recordHistoryBlocks({ before: from, after: to });
    if (metric.unit !== "game_ticks" || typeof to !== "number")
      return metric.unit === "blocks" ? metricValue(to, "blocks") : metric.display;
    const unit = timeUnit([typeof from === "number" ? from : null, to]);
    const value =
      typeof from !== "number" || from === to
        ? metricValue(to, "game_ticks", unit)
        : unit === "seconds"
          ? m.recordHistorySeconds({
              before: from / TICKS_PER_SECOND,
              after: to / TICKS_PER_SECOND,
            })
          : m.recordHistoryTicks({ before: from, after: to });
    // Blocks name what they measure; a time could be any of several.
    return m.recordHistoryMetric({ label: metricLabel(key), value });
  }

  const items = $derived(
    history
      .map((period, index) => {
        const builds =
          period.holders?.map((holder) => ({
            id: holder.build_id,
            label:
              holder.creators.length > 0
                ? formatList(holder.creators.map(({ name }) => name))
                : buildName(holder),
          })) ?? period.build_ids.map((id) => ({ id, label: m.recordHistoryBuild({ id }) }));
        const hidden = builds.length - HOLDER_LIMIT;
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
          description: improvement(period, history[index - 1]),
          tone: period.held_until == null ? ("accent" as const) : undefined,
        };
      })
      .toReversed(),
  );
</script>

<Timeline {items} {label} />
