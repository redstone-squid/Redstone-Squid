<script lang="ts">
  import type { RecordView } from "@/generated/types.gen";
  import { durationText, timeUnit } from "@/locales/durations";
  import * as m from "@/locales/messages.gen";
  import { recordFactLabel } from "@/locales/vocabulary.gen";
  import FrontierChart from "@/ui/chart/FrontierChart.svelte";
  import type { FrontierMark } from "@/ui/chart/types";
  import { buildHref, metricValue, timingMethods } from "./presentation";

  /**
   * A frontier record's points as a staircase of size against the first timing, each point
   * linking its holder. Hydrate it for the tooltip and keyboard focus.
   */
  let { record }: { record: Pick<RecordView, "build_kind" | "frontier"> } = $props();
  const methods = $derived(timingMethods(record.build_kind));
  const speed = $derived(recordFactLabel(methods[0]));
  // One unit for every tick on the speed axis.
  const unit = $derived(
    timeUnit((record.frontier?.points ?? []).flatMap((point) => point.timings[0] ?? [])),
  );
  // Holders stack one per line rather than being counted; only a crowd past the limit is summarised.
  const HOLDER_LIMIT = 6;
  const holderNames = (ids: number[]) => {
    const names = ids.slice(0, HOLDER_LIMIT).map((id) => m.recordHistoryBuild({ id }));
    const hidden = ids.length - names.length;
    return hidden > 0 ? [...names, m.recordFrontierMoreHolders({ count: hidden })] : names;
  };
  // The first timing is the speed axis. A point that ties it on the previous point wins on
  // the first later timing that differs, which the chart names on the flat step.
  const marks = $derived(
    (record.frontier?.points ?? []).map((point, index, points): FrontierMark => {
      const previous = points[index - 1];
      const decisive =
        previous === undefined ? -1 : point.timings.findIndex((t, i) => t !== previous.timings[i]);
      const before = previous?.timings[decisive];
      const after = point.timings[decisive];
      const fact = recordFactLabel(methods[decisive] ?? methods[0]);
      const holder = point.holder_ids[0];
      return {
        id: String(point.volume),
        x: point.volume,
        y: point.timings[0] ?? null,
        tiebreak:
          decisive <= 0 || after == null
            ? undefined
            : before == null
              ? m.recordFrontierMeasured({ fact })
              : m.recordFrontierSaved({ fact, amount: durationText(before - after) }),
        label:
          point.volume === null
            ? m.recordFrontierUnknownVolume()
            : metricValue(point.volume, "blocks"),
        // The table lists every timing; the tooltip keeps the speed axis and the deciding one.
        details: [
          ...[0, ...(decisive > 0 ? [decisive] : [])].map((i) => {
            const ticks = point.timings[i];
            return {
              label: recordFactLabel(methods[i] ?? methods[0]),
              value: ticks == null ? m.buildTimingUnknown() : metricValue(ticks, "game_ticks"),
              changed: i === decisive,
            };
          }),
          ...(holder === undefined
            ? []
            : [
                {
                  label: m.recordFrontierHolders({ count: point.holder_ids.length }),
                  value: holderNames(point.holder_ids),
                },
              ]),
        ],
        href: holder === undefined ? undefined : buildHref(holder),
      };
    }),
  );
</script>

<FrontierChart
  title={m.recordFrontierChart({ fact: speed })}
  description={m.recordFrontierChartDescription()}
  {marks}
  x={{ label: m.recordFrontierVolumeAxis() }}
  y={{ label: speed, format: (ticks) => durationText(ticks, unit) }}
  interactive
  labels={{
    showData: m.catalogueShowData(),
    unknown: m.buildTimingUnknown(),
    improved: m.recordFrontierImproved(),
    tiebreak: m.recordFrontierTiebreak(),
  }}
/>
