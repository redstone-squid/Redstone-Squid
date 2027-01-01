<script lang="ts">
  import BuildLabel from "@/features/catalogue/builds/BuildLabel.svelte";
  import { buildHref } from "@/features/catalogue/builds/presentation";
  import { linkPreview } from "@/features/catalogue/links";
  import { frontierTiming, metricValue } from "@/features/catalogue/measurements";
  import type {
    FrontierImpact,
    FrontierPoint,
    FrontierRival,
    PreviewHolder,
  } from "@/generated/types.gen";
  import { timeUnit } from "@/locales/durations";
  import * as m from "@/locales/messages.gen";
  import { recordFactLabel } from "@/locales/vocabulary.gen";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";

  /**
   * Where a build lands on a speed-size frontier: its own point, then only the points it knocks
   * off, matches, sits between or is beaten by. `holders` names the builds on those points.
   */
  let { frontier, holders }: { frontier: FrontierImpact; holders: PreviewHolder[] } = $props();
  const roles = {
    displaced: m.submissionFrontierDisplaced,
    matched: m.submissionFrontierMatched,
    smaller: m.submissionFrontierSmaller,
    faster: m.submissionFrontierFaster,
    beaten_by: m.submissionFrontierBeatenBy,
  } as const satisfies Record<FrontierRival["role"], unknown>;
  const named = $derived(new Map(holders.map((holder) => [holder.build_id, holder])));
  const previous = $derived(frontier.previous ?? []);
  // One unit for every time, so they compare at a glance.
  const unit = $derived(
    timeUnit(
      [...frontier.points, ...previous, ...frontier.rivals.map(({ point }) => point)].flatMap(
        ({ timings }) => timings,
      ),
    ),
  );
  // The main timing goes without a label; the later ones, listed when they decide, need theirs.
  const performance = ({ volume, timings }: FrontierPoint) =>
    [
      volume === null ? m.recordFrontierUnknownVolume() : metricValue(volume, "blocks"),
      ...frontier.timings.map((fact, index) => {
        const label = recordFactLabel(fact);
        const ticks = timings[index];
        if (ticks == null) return m.recordHistoryMetric({ label, value: m.buildTimingUnknown() });
        const value = frontierTiming(fact, ticks, unit);
        return index === 0 ? value : m.recordHistoryMetric({ label, value });
      }),
    ].join(" · ");
  const own = $derived(frontier.points.map(performance).join(", "));
  const notes = $derived([
    ...(frontier.is_new &&
    previous.length === 0 &&
    !frontier.rivals.some(({ role }) => role === "displaced")
      ? [m.submissionFrontierFillsGap()]
      : []),
    ...(frontier.ends ?? []).map((end) =>
      end === "smallest" ? m.submissionFrontierSmallest() : m.submissionFrontierFastest(),
    ),
  ]);
  // Only the smallest point can lack a time, and only the fastest a volume.
  const warnings = $derived(
    frontier.rivals.flatMap(({ unmeasured, point }) => {
      if (unmeasured == null) return [];
      const limit =
        unmeasured === "fixed_volume"
          ? metricValue(frontier.points.at(-1)?.volume ?? 0, "blocks")
          : frontierTiming(unmeasured, frontier.points[0]?.timings[0] ?? 0, unit);
      const build = point.holder_ids.map((id) => m.submissionBuildNumber({ id })).join(", ");
      return [m.submissionFrontierUnmeasured({ build, fact: recordFactLabel(unmeasured), limit })];
    }),
  );
</script>

<Text size="sm" weight="semibold" numeric>
  {#if previous.length > 0}{m.submissionRecordsDelta({
      holder: previous.map(performance).join(", "),
      candidate: own,
    })}{:else if frontier.is_new}{m.submissionFrontierNew({ point: own })}{:else}{own}{/if}
</Text>
{#each notes as note (note)}<Text size="sm" tone="muted">{note}</Text>{/each}
{#each frontier.rivals as { role, point } (`${role} ${JSON.stringify([point.volume, point.timings])}`)}
  <Text size="sm">
    <span class="text-fg-muted">{roles[role]()}</span>
    <Text as="span" size="sm" weight="semibold" numeric>{performance(point)}</Text>
    {#each point.holder_ids as id (id)}
      {@const holder = named.get(id)}
      <!-- A lone holder ends the line; several get a line each. -->
      {#if point.holder_ids.length > 1}<br />{/if}
      <Link href={buildHref(id)} hoverCard={linkPreview.build(id)}>
        {#if holder?.catalogue_name}<BuildLabel
            build={{ ...holder, catalogue_name: holder.catalogue_name }}
            subtitle={false}
            hint
          />{:else}{m.submissionBuildNumber({ id })}{/if}
      </Link>
    {/each}
  </Text>
{/each}
{#each warnings as warning (warning)}<Text size="sm" tone="warning">{warning}</Text>{/each}
