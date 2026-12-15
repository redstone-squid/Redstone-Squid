<script lang="ts">
  import BuildLabel from "./BuildLabel.svelte";
  import type { MetricDelta, PreviewRecord, RecordPreview } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
  import { timeUnit } from "@/locales/durations";
  import * as m from "@/locales/messages.gen";
  import { recordFactLabel, versionScopeLabel } from "@/locales/vocabulary.gen";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import VisuallyHidden from "@/ui/content/VisuallyHidden.svelte";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import {
    buildHref,
    metricLabel,
    metricValue,
    recordHref,
    releaseNumber,
    linkPreview,
  } from "./presentation";

  /**
   * The records a submission would hold, share, tie, or lose against the builds approved today,
   * one compact row each, with the facts still needed to decide. Records it would lose fold
   * away, since reviewers rarely need them. An edit preview shows the build's previous and new
   * results for each affected record and folds the rest.
   * Renders nothing when the build enters no category.
   */
  let { preview }: { preview: RecordPreview } = $props();
  const outcomes = {
    holds: { label: m.submissionRecordsHolds, tone: "success" },
    shares: { label: m.submissionRecordsShares, tone: "info" },
    ties_later: { label: m.submissionRecordsTies, tone: "neutral" },
    undecided: { label: m.submissionRecordsUndecided, tone: "warning" },
    loses: { label: m.submissionRecordsLoses, tone: "danger" },
  } as const satisfies Record<PreviewRecord["outcome"], unknown>;
  const order = Object.keys(outcomes) as PreviewRecord["outcome"][];
  const sorted = $derived(
    preview.records.toSorted((a, b) => order.indexOf(a.outcome) - order.indexOf(b.outcome)),
  );
  // The build's result before an edit, for rows in a compared preview.
  const previousOutcomes = {
    holds: m.submissionRecordsNowHolds,
    shares: m.submissionRecordsNowShares,
    ties_later: m.submissionRecordsNowTies,
    undecided: m.submissionRecordsUndecided,
    loses: m.submissionRecordsNowLoses,
  } as const satisfies Record<PreviewRecord["outcome"], unknown>;
  const changed = $derived(
    preview.compared ? sorted.filter((row) => row.previous_outcome !== row.outcome) : [],
  );
  const unchanged = $derived(
    preview.compared ? sorted.filter((row) => row.previous_outcome === row.outcome) : [],
  );
  const left = $derived(preview.left ?? []);
  const contested = $derived(sorted.filter((row) => row.outcome !== "loses"));
  const lost = $derived(sorted.filter((row) => row.outcome === "loses"));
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
{#snippet records(rows: PreviewRecord[], leaving: PreviewRecord[] = [])}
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
        description={row.release ? releaseNumber(row.release) : versionScopeLabel("all_time")}
      >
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
        <!-- Each holder gets a line, and its comparison the line below: almost every record has one. -->
        {#each row.current_holders as holder (holder.build_id)}
          <Text size="sm">
            {m.submissionRecordsCurrentHolder()}
            <Link href={buildHref(holder.build_id)} hoverCard={linkPreview.build(holder.build_id)}>
              {#if holder.catalogue_name}<BuildLabel
                  build={{ ...holder, catalogue_name: holder.catalogue_name }}
                  subtitle={false}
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
        {#each row.missing as gap (`${gap.fact}-${String(gap.build_id)}`)}
          <Text size="sm" tone="warning">
            {gap.build_id === null
              ? m.submissionRecordsMissingThis({ fact: recordFactLabel(gap.fact) })
              : m.submissionRecordsMissingOther({
                  fact: recordFactLabel(gap.fact),
                  build: m.submissionBuildNumber({ id: gap.build_id }),
                })}
          </Text>
        {/each}
      </ListItem>
    {/each}
  </List>
{/snippet}

{#if preview.records.length > 0 || left.length > 0 || preview.missing_fields.length > 0}
  <Section
    title={m.submissionRecords()}
    description={preview.compared
      ? m.submissionRecordsComparedExplanation()
      : m.submissionRecordsExplanation()}
  >
    {#if preview.missing_fields.length > 0}
      <Notice
        tone="warning"
        title={m.submissionRecordsMissingFields({
          fields: formatList(preview.missing_fields.map(metricLabel)),
        })}
      />
    {/if}
    {#if preview.compared}
      {#if changed.length > 0 || left.length > 0}
        {@render records(changed, left)}
      {:else}
        <Text tone="muted">{m.submissionRecordsNoneChanged()}</Text>
      {/if}
      {#if unchanged.length > 0}
        <Disclosure summary={m.submissionRecordsUnchanged({ count: unchanged.length })}>
          {@render records(unchanged)}
        </Disclosure>
      {/if}
    {:else}
      {#if contested.length > 0}
        {@render records(contested)}
      {:else if lost.length > 0}
        <Text tone="muted">{m.submissionRecordsNoneContested()}</Text>
      {/if}
      {#if lost.length > 0}
        <Disclosure summary={m.submissionRecordsLosesSummary({ count: lost.length })}>
          {@render records(lost)}
        </Disclosure>
      {/if}
    {/if}
  </Section>
{/if}
