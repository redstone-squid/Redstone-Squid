<script lang="ts">
  import BuildLabel from "./BuildLabel.svelte";
  import type { MetricDelta, PreviewRecord, RecordPreview } from "@/generated/types.gen";
  import { formatList } from "@/locales/format";
  import { timeUnit } from "@/locales/durations";
  import * as m from "@/locales/messages.gen";
  import { recordFactLabel, versionScopeLabel } from "@/locales/vocabulary.gen";
  import Heading from "@/ui/content/Heading.svelte";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Card from "@/ui/data/Card.svelte";
  import Badge from "@/ui/feedback/Badge.svelte";
  import Notice from "@/ui/feedback/Notice.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { buildHref, metricLabel, metricValue, recordHref } from "./presentation";

  /**
   * The records a submission would hold, share, tie, or lose against the builds approved today,
   * how its numbers compare with each current holder's, and which facts are still needed to
   * decide. Renders nothing when the build enters no record category.
   */
  let { preview }: { preview: RecordPreview } = $props();
  const outcomes = {
    holds: { label: m.submissionRecordsHolds, tone: "success" },
    shares: { label: m.submissionRecordsShares, tone: "info" },
    ties_later: { label: m.submissionRecordsTies, tone: "neutral" },
    loses: { label: m.submissionRecordsLoses, tone: "danger" },
    undecided: { label: m.submissionRecordsUndecided, tone: "warning" },
  } as const satisfies Record<PreviewRecord["outcome"], unknown>;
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
</script>

{#if preview.records.length > 0 || preview.missing_fields.length > 0}
  <Section title={m.submissionRecords()} description={m.submissionRecordsExplanation()}>
    {#if preview.missing_fields.length > 0}
      <Notice
        tone="warning"
        title={m.submissionRecordsMissingFields({
          fields: formatList(preview.missing_fields.map(metricLabel)),
        })}
      />
    {/if}
    <Layout as="ul" pattern="stack" gap="md">
      {#each preview.records as row (JSON.stringify( [row.category_key, row.criterion, row.version_id] ))}
        {@const outcome = outcomes[row.outcome]}
        <Card as="li">
          <Layout pattern="split" align="start">
            <Layout pattern="stack" gap="2xs">
              <Heading level={3} size="md">
                {#if row.record_id !== null}
                  <Link
                    href={recordHref({
                      record_id: row.record_id,
                      catalogue_name: row.catalogue_name,
                      edition: row.edition,
                      release: row.version_id === null ? null : { version_id: row.version_id },
                    })}
                    variant="standalone">{row.catalogue_name.inline}</Link
                  >
                {:else}{row.catalogue_name.inline}{/if}
              </Heading>
              <Text size="sm" tone="muted">{row.release ?? versionScopeLabel("all_time")}</Text>
            </Layout>
            <Badge tone={outcome.tone} size="md" dot>{outcome.label()}</Badge>
          </Layout>
          {#if row.outcome === "ties_later"}
            <Text size="sm" tone="muted">{m.submissionRecordsTiesDescription()}</Text>
          {/if}
          {#each row.current_holders as holder (holder.build_id)}
            <Layout pattern="stack" gap="xs">
              <Text size="sm">
                {m.submissionRecordsCurrentHolder()}
                <Link href={buildHref(holder.build_id)}>
                  {#if holder.catalogue_name}<BuildLabel
                      build={{ ...holder, catalogue_name: holder.catalogue_name }}
                    />{:else}{m.submissionBuildNumber({ id: holder.build_id })}{/if}
                </Link>
              </Text>
              {#each holder.deltas as delta (delta.metric)}
                {@const result = comparison(delta)}
                <Layout pattern="cluster" gap="sm" align="baseline">
                  <Text as="span" size="sm" tone="muted">{metricLabel(delta.metric)}</Text>
                  <Text as="span" weight="semibold" numeric>
                    {m.submissionRecordsDelta({
                      holder: metricValue(delta.holder, delta.unit, deltaUnit(delta)),
                      candidate: metricValue(delta.candidate, delta.unit, deltaUnit(delta)),
                    })}
                  </Text>
                  <Badge tone={result.tone}>{result.text}</Badge>
                </Layout>
              {/each}
            </Layout>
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
        </Card>
      {/each}
    </Layout>
  </Section>
{/if}
