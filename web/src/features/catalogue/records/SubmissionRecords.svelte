<script lang="ts">
  import BuildLabel from "@/features/catalogue/builds/BuildLabel.svelte";
  import type { MetricDelta, PreviewRecord, RecordPreview } from "@/generated/types.gen";
  import { timeUnit } from "@/locales/durations";
  import * as m from "@/locales/messages.gen";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import VisuallyHidden from "@/ui/content/VisuallyHidden.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { buildHref } from "@/features/catalogue/builds/presentation";
  import { editionLabel } from "@/features/catalogue/releases";
  import { metricLabel, metricValue } from "@/features/catalogue/measurements";
  import FrontierImpact from "./FrontierImpact.svelte";
  import { recordHref } from "./presentation";
  import { linkPreview } from "@/features/catalogue/links";

  /**
   * The records a submission would hold, share or tie against the builds approved today, one
   * compact row each, or the results an edit would change. The server leaves out records the
   * build would lose and those that follow from another. Renders nothing when none are left.
   */
  let { preview }: { preview: RecordPreview } = $props();
  const outcomes = {
    holds: { label: m.submissionRecordsHolds, tone: "success" },
    shares: { label: m.submissionRecordsShares, tone: "info" },
    ties_later: { label: m.submissionRecordsTies, tone: "neutral" },
    undecided: { label: m.submissionRecordsUndecided, tone: "warning" },
    loses: { label: m.submissionRecordsLoses, tone: "danger" },
  } as const satisfies Record<PreviewRecord["outcome"], unknown>;
  // The build's result before an edit, for rows in a compared preview.
  const previousOutcomes = {
    holds: m.submissionRecordsNowHolds,
    shares: m.submissionRecordsNowShares,
    ties_later: m.submissionRecordsNowTies,
    undecided: m.submissionRecordsUndecided,
    loses: m.submissionRecordsNowLoses,
  } as const satisfies Record<PreviewRecord["outcome"], unknown>;
  const left = $derived(preview.left ?? []);
  // Every metric a record compares is better lower: fewer ticks, fewer blocks, an earlier date.
  // The holder's value, the candidate's, and their difference share one unit.
  const deltaUnit = (delta: MetricDelta) =>
    timeUnit([delta.holder, delta.candidate].filter((value) => typeof value === "number"));
  const comparison = (delta: MetricDelta) => {
    const amount = metricValue(Math.abs(delta.difference), delta.unit, deltaUnit(delta));
    if (delta.difference < 0)
      return { text: m.submissionRecordsBetter({ amount }), tone: "success" } as const;
    if (delta.difference > 0)
      return { text: m.submissionRecordsWorse({ amount }), tone: "danger" } as const;
    return { text: m.submissionRecordsEqual(), tone: "neutral" } as const;
  };
  const rowKey = (row: PreviewRecord) =>
    JSON.stringify([
      row.edition,
      row.catalogue_name.inline,
      row.criterion,
      row.release?.version_id,
    ]);
</script>

<!-- `leaving` rows follow in the same list, each at the result the build would give up. -->
{#snippet records(rows: PreviewRecord[], leaving: PreviewRecord[])}
  <List>
    {#each [...rows.map((row) => [row, false] as const), ...leaving.map((row) => [row, true] as const)] as [row, leaves] (rowKey(row))}
      {@const outcome = outcomes[row.outcome]}
      {@const previous = leaves ? row.outcome : row.previous_outcome}
      <ListItem
        density="compact"
        title={row.catalogue_name.inline}
        href={row.record_id === null ? undefined : recordHref({ ...row, record_id: row.record_id })}
        hoverCard={row.record_id === null
          ? undefined
          : linkPreview.record({ ...row, record_id: row.record_id })}
      >
        {#snippet meta()}{editionLabel(row.edition)}{/snippet}
        {#snippet trailing()}
          {#if preview.compared}
            <Badge
              >{previous == null
                ? m.submissionRecordsNotEntered()
                : previousOutcomes[previous]()}</Badge
            >
            <span aria-hidden="true">→</span>
            <VisuallyHidden>{m.submissionRecordsThen()}</VisuallyHidden>
          {/if}
          {#if leaves}<Badge tone="neutral" dot>{m.submissionRecordsLeaves()}</Badge>
          {:else}<Badge tone={outcome.tone} dot>{outcome.label()}</Badge>{/if}
        {/snippet}
        {#if row.outcome === "ties_later"}
          <Text size="sm" tone="muted">{m.submissionRecordsTiesDescription()}</Text>
        {/if}
        {#if row.frontier}<FrontierImpact
            frontier={row.frontier}
            holders={row.current_holders}
          />{:else}
          <!-- Each holder gets a line, and its comparison the line below: almost every record has one. -->
          {#each row.current_holders as holder (holder.build_id)}
            <Text size="sm">
              {m.submissionRecordsCurrentHolder()}
              <Link
                href={buildHref(holder.build_id)}
                hoverCard={linkPreview.build(holder.build_id)}
              >
                {#if holder.catalogue_name}<BuildLabel
                    build={{ ...holder, catalogue_name: holder.catalogue_name }}
                    subtitle={false}
                    hint
                  />{:else}{m.submissionBuildNumber({ id: holder.build_id })}{/if}
              </Link>
            </Text>
            {#if holder.deltas.length > 0}
              <Layout pattern="cluster" gap="sm" align="baseline">
                {#each holder.deltas as delta (delta.metric)}
                  {@const result = comparison(delta)}
                  <Text as="span" size="sm">
                    <span class="text-fg-muted">{metricLabel(delta.metric)}</span>
                    <Text as="span" weight="semibold" numeric>
                      {m.submissionRecordsDelta({
                        holder: metricValue(delta.holder, delta.unit, deltaUnit(delta)),
                        candidate: metricValue(delta.candidate, delta.unit, deltaUnit(delta)),
                      })}
                    </Text>
                    <Text as="span" tone={result.tone === "neutral" ? "muted" : result.tone}
                      >({result.text})</Text
                    >
                  </Text>
                {/each}
              </Layout>
            {/if}
          {/each}
        {/if}
      </ListItem>
    {/each}
  </List>
{/snippet}

{#if preview.records.length > 0 || left.length > 0}
  <Section
    title={m.submissionRecords()}
    description={preview.compared ? m.submissionRecordsComparedExplanation() : undefined}
  >
    {@render records(preview.records, left)}
  </Section>
{/if}
