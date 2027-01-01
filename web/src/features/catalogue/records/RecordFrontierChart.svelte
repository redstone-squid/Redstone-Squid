<script lang="ts">
  import { partition } from "es-toolkit";
  import { unwrap } from "@/api-client/api-error";
  import { BrowserApi } from "@/api-client/mutation";
  import { recordsCompetitors } from "@/generated/sdk.gen";
  import type { MeasuredBuilds, RecordView } from "@/generated/types.gen";
  import { TICKS_PER_SECOND, timeUnit } from "@/locales/durations";
  import * as m from "@/locales/messages.gen";
  import { recordFactLabel } from "@/locales/vocabulary.gen";
  import FrontierChart from "@/ui/chart/FrontierChart.svelte";
  import MetaList from "@/ui/content/MetaList.svelte";
  import CheckField from "@/ui/forms/CheckField.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import type { FrontierMark } from "@/ui/chart/types";
  import { buildHref } from "@/features/catalogue/builds/presentation";
  import { frontierTiebreak, HOLDER_LIMIT, timingMethods } from "./presentation";
  import { frontierTiming, metricValue } from "@/features/catalogue/measurements";

  /**
   * A frontier record's points as a staircase of size against the first timing, each point
   * linking its holder. Hydrate it for the tooltip and keyboard focus, and with `source` to add
   * the other builds the record compares as dots, once they load. `competitors` gives them
   * directly instead.
   */
  type Props = {
    record: Pick<RecordView, "record_id" | "build_kind" | "frontier">;
    /** The API, and the scope the page was asked for: `all_time`, a release or an alias. */
    source?: { apiBaseUrl: string; scope: string };
    competitors?: MeasuredBuilds;
  };
  let { record, source, competitors }: Props = $props();
  let loaded = $state.raw<MeasuredBuilds>();
  // A plain request, since the chart asks once and a query cache would weigh more than the dots.
  $effect(() => {
    if (source === undefined) return;
    const controller = new AbortController();
    recordsCompetitors({
      client: new BrowserApi(source.apiBaseUrl).client,
      path: { record_id: record.record_id },
      query: { version: source.scope },
      signal: controller.signal,
    })
      .then(unwrap)
      .then((found) => {
        if (!controller.signal.aborted) loaded = found;
      })
      // The frontier stands without them.
      .catch(() => undefined);
    return () => controller.abort();
  });
  let showOthers = $state(true);
  const methods = $derived(timingMethods(record.build_kind));
  const speed = $derived(recordFactLabel(methods[0]));
  // One unit for every tick on the speed axis.
  const unit = $derived(
    timeUnit((record.frontier?.points ?? []).flatMap((point) => point.timings[0] ?? [])),
  );
  // The axes fit the frontier with room above it for nearby builds. They ignore the other builds,
  // so nothing moves when those load or are hidden and one huge build can't flatten the line.
  const domain = (values: (number | null | undefined)[]): [number, number] | undefined => {
    const known = values.filter((value) => value != null);
    return known.length === 0 ? undefined : [Math.min(...known) / 1.3, Math.max(1, ...known) * 2.5];
  };
  const xDomain = $derived(domain((record.frontier?.points ?? []).map(({ volume }) => volume)));
  const yDomain = $derived(
    domain((record.frontier?.points ?? []).map(({ timings }) => timings[0])),
  );
  const compared = $derived(competitors ?? loaded);
  const others = $derived.by(() => {
    const ranked = new Set(
      (record.frontier?.points ?? []).flatMap(({ holder_ids, tied_ids }) => [
        ...holder_ids,
        ...tied_ids,
      ]),
    );
    return (compared?.builds ?? []).filter(({ id }) => !ranked.has(id));
  });
  const [charted, offChart] = $derived(
    partition(
      others,
      ({ volume, time }) =>
        (xDomain === undefined || volume <= xDomain[1]) &&
        (yDomain === undefined || time <= yDomain[1]),
    ),
  );
  const dots = $derived(
    charted.map(({ id, name, volume, time }): FrontierMark => ({
      id: `build-${String(id)}`,
      x: volume,
      y: time,
      label: name,
      details: [
        { label: m.catalogueVolume(), value: metricValue(volume, "blocks") },
        { label: speed, value: frontierTiming(methods[0], time) },
      ],
      href: buildHref(id),
    })),
  );
  const holderNames = (ids: number[]) => {
    const names = ids.slice(0, HOLDER_LIMIT).map((id) => m.recordHistoryBuild({ id }));
    const hidden = ids.length - names.length;
    return hidden > 0 ? [...names, m.recordMoreHolders({ count: hidden })] : names;
  };
  // The first timing is the speed axis. A point that ties it on the previous point wins on
  // the first later timing that differs, which the chart names on the flat step.
  const marks = $derived(
    (record.frontier?.points ?? []).map((point, index, points): FrontierMark => {
      const { decisive, text } = frontierTiebreak(record.build_kind, point, points[index - 1]);
      const holder = point.holder_ids[0];
      return {
        id: String(point.volume),
        x: point.volume,
        y: point.timings[0] ?? null,
        tiebreak: text,
        label:
          point.volume === null
            ? m.recordFrontierUnknownVolume()
            : metricValue(point.volume, "blocks"),
        // The table lists every timing; the tooltip keeps the speed axis and the deciding one.
        details: [
          ...[0, ...(decisive > 0 ? [decisive] : [])].map((i) => {
            const ticks = point.timings[i];
            const method = methods[i] ?? methods[0];
            return {
              label: recordFactLabel(method),
              value: ticks == null ? m.buildTimingUnknown() : frontierTiming(method, ticks),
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

{#if others.length > 0}
  <Layout pattern="split" gap="sm">
    <CheckField
      label={m.recordFrontierShowOthers({ count: others.length })}
      bind:checked={showOthers}
    />
    {#if showOthers}
      <MetaList
        items={[
          m.recordFrontierOthersShown({ count: charted.length }),
          ...(offChart.length > 0
            ? [m.recordFrontierOthersOffChart({ count: offChart.length })]
            : []),
          ...(compared !== undefined && compared.unmeasured > 0
            ? [m.recordFrontierOthersUnmeasured({ count: compared.unmeasured })]
            : []),
        ]}
      />
    {/if}
  </Layout>
{/if}
<FrontierChart
  title={m.recordFrontierChart({ fact: speed })}
  description={m.recordFrontierChartDescription()}
  {marks}
  others={showOthers ? dots : []}
  x={{ label: m.recordFrontierVolumeAxis(), domain: xDomain }}
  y={{
    label: speed,
    domain: yDomain,
    format: (ticks) => frontierTiming(methods[0], ticks, unit),
    ...(methods[0] === "speed"
      ? { rate: TICKS_PER_SECOND }
      : { tickUnit: unit === "seconds" ? TICKS_PER_SECOND : 1 }),
  }}
  interactive
  labels={{
    showData: m.catalogueShowData(),
    unknown: m.buildTimingUnknown(),
  }}
/>
