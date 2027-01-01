<script lang="ts">
  import type { Snippet } from "svelte";
  import type { PublicBuildSummary, RecordView } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import { recordCriterionLabel, recordFactLabel } from "@/locales/vocabulary.gen";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import BuildLabel from "@/features/catalogue/builds/BuildLabel.svelte";
  import BuildPreview from "@/features/catalogue/builds/BuildPreview.svelte";
  import CreatorLinks from "@/features/catalogue/creators/CreatorLinks.svelte";
  import RecordFrontierChart from "./RecordFrontierChart.svelte";
  import { buildHref } from "@/features/catalogue/builds/presentation";
  import { frontierTiebreak, timingMethods } from "./presentation";
  import { linkPreview } from "@/features/catalogue/links";
  import { frontierTiming, metricValue } from "@/features/catalogue/measurements";

  /**
   * A frontier record: the chart of size against speed, then each step as the build that holds
   * it, smallest first, with the volume and speed that put it there. `chart` replaces the static
   * chart, such as with a hydrated one.
   */
  let { record, chart }: { record: RecordView; chart?: Snippet } = $props();
  const builds = $derived(
    new Map([...(record.tied_builds ?? []), ...record.holder_builds].map((b) => [b.id, b])),
  );
  const [fact] = $derived(timingMethods(record.build_kind));
  const steps = $derived(
    (record.frontier?.points ?? []).map((point, index, points) => ({
      key: String(point.volume),
      holders: point.holder_ids.map((id) => builds.get(id) ?? id),
      tied: point.tied_ids.map((id) => builds.get(id) ?? id),
      // Only the ends of a frontier of several steps lead on a single measure.
      end:
        points.length < 2
          ? undefined
          : index === 0
            ? recordCriterionLabel("smallest")
            : index === points.length - 1
              ? recordCriterionLabel("fastest")
              : undefined,
      // Units name the measures, so the numbers need no labels unless they are unknown.
      volume:
        point.volume === null
          ? m.recordFrontierUnknownVolume()
          : metricValue(point.volume, "blocks"),
      speed:
        point.timings[0] == null
          ? m.recordHistoryMetric({ label: recordFactLabel(fact), value: m.buildTimingUnknown() })
          : frontierTiming(fact, point.timings[0]),
      tiebreak: frontierTiebreak(record.build_kind, point, points[index - 1]).text,
    })),
  );
</script>

{#snippet buildLink(build: PublicBuildSummary | number)}
  {@const id = typeof build === "number" ? build : build.id}
  <Link href={buildHref(id)} hoverCard={linkPreview.build(id)}
    >{#if typeof build === "number"}{m.recordHistoryBuild({ id })}{:else}<BuildLabel
        {build}
        subtitle={false}
        hint
      />{/if}</Link
  >
{/snippet}

<Layout pattern="stack" gap="xl">
  {#if chart}{@render chart()}{:else}<RecordFrontierChart {record} />{/if}
  <Section title={m.recordFrontierSteps()} description={m.recordFrontierStepsDescription()}>
    <List>
      {#each steps as step (step.key)}
        {@const [only] = step.holders.length === 1 ? step.holders : []}
        {@const pictured = step.holders.find((holder) => typeof holder !== "number")}
        <ListItem
          href={only === undefined
            ? undefined
            : buildHref(typeof only === "number" ? only : only.id)}
        >
          {#snippet title()}
            {#if only !== undefined}
              {#if typeof only === "number"}{m.recordHistoryBuild({ id: only })}{:else}<BuildLabel
                  build={only}
                />{/if}
            {:else}
              <!-- One holder per line, as on every record. -->
              <Layout pattern="stack" gap="xs">
                {#each step.holders as holder (typeof holder === "number" ? holder : holder.id)}
                  {@render buildLink(holder)}
                {/each}
              </Layout>
            {/if}
          {/snippet}
          {#snippet leading()}
            {#if pictured}
              <BuildPreview build={pictured} thumbnail="wide" class="w-14 rounded-xs @sm:w-24" />
            {/if}
          {/snippet}
          {#snippet meta()}
            {#if step.end}<span>{step.end}</span>{/if}
          {/snippet}
          {#snippet trailing()}
            <div
              class="grid max-w-20 justify-items-end text-end wrap-anywhere tabular-nums @sm:max-w-none"
            >
              <span class="font-semibold">{step.volume}</span>
              <span class="font-semibold">{step.speed}</span>
              {#if step.tiebreak}<span class="text-xs text-fg-muted">{step.tiebreak}</span>{/if}
            </div>
          {/snippet}
          {#if only !== undefined && typeof only !== "number" && only.creators.length > 0}
            <CreatorLinks creators={only.creators} />
          {/if}
          {#if step.tied.length > 0}
            <Text size="sm" tone="muted"
              >{m.recordFrontierTied()}
              {#each step.tied as build, index (typeof build === "number" ? build : build.id)}{#if index > 0},
                {/if}{@render buildLink(build)}{/each}</Text
            >
          {/if}
        </ListItem>
      {/each}
    </List>
  </Section>
</Layout>
