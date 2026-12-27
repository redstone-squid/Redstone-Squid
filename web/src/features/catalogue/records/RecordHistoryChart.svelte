<script lang="ts">
  import type { RecordCriterion, RecordHolderPeriod } from "@/generated/types.gen";
  import { durationText, timeUnit } from "@/locales/durations";
  import * as m from "@/locales/messages.gen";
  import SeriesChart from "@/ui/chart/SeriesChart.svelte";
  import { buildHref } from "@/features/catalogue/builds/presentation";
  import { decidingMetrics, metricLabel } from "@/features/catalogue/measurements";

  /**
   * How a record fell over time: the measure it is decided by first, each step linking the build
   * that set it. `releases` mark when Minecraft versions came out, since a release can make a
   * better build possible.
   */
  type Props = {
    history: RecordHolderPeriod[];
    criterion: RecordCriterion;
    releases?: { label: string; date: string }[];
  };
  let { history, criterion, releases = [] }: Props = $props();
  const steps = $derived(
    history.flatMap((period) => {
      const [headline] = decidingMetrics({ criterion, metrics: period.metrics });
      return headline !== undefined && typeof headline.metric.value === "number"
        ? [{ period, key: headline.key, value: headline.metric.value }]
        : [];
    }),
  );
  const measure = $derived(metricLabel(steps[0]?.key ?? "volume"));
  const values = $derived(steps.map(({ value }) => value));
  const unit = $derived(timeUnit(values));
  const low = $derived(Math.min(...values));
  const high = $derived(Math.max(...values));
  // Records improve in small steps, which an axis from zero would flatten.
  const room = $derived(Math.max(1, (high - low) * 0.15));
  const points = $derived(
    steps.map(({ period, value }) => ({
      x: new Date(period.held_from),
      y: value,
      href: period.build_ids[0] === undefined ? undefined : buildHref(period.build_ids[0]),
    })),
  );
</script>

{#if points.length > 1}
  <SeriesChart
    title={m.recordHistoryKnown()}
    description={m.recordHistoryChart({ measure })}
    kind="step"
    height="sm"
    x={{
      type: "time",
      label: m.recordHistoryDate(),
      format: (value) => m.recordHistoryMonth({ date: value as Date }),
    }}
    y={{
      label: measure,
      domain: [Math.max(0, low - room), high + room],
      format: (value) => (steps[0]?.key === "volume" ? String(value) : durationText(value, unit)),
    }}
    series={[{ id: "record", label: measure, tone: 1, points }]}
    moments={releases.map(({ label, date }) => ({ label, x: new Date(date) }))}
    labels={{ showData: m.catalogueShowData() }}
  />
{/if}
