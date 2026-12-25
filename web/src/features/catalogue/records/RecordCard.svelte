<script lang="ts">
  import type { PublicRecordSummary } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import MetaList from "@/ui/content/MetaList.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Card from "@/ui/data/Card.svelte";
  import StatGroup from "@/ui/data/StatGroup.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import BuildMention from "@/features/catalogue/builds/BuildMention.svelte";
  import { HOLDER_LIMIT, recordHref } from "./presentation";
  import { holderBuild } from "@/features/catalogue/builds/presentation";
  import { recordMeasurements } from "@/features/catalogue/measurements";
  import { releaseNumber } from "@/features/catalogue/releases";

  /**
   * A record as a card linking to its page: the numbers that decide it, and its holder in the
   * footer. The title already names the build kind, and a concrete release is shown for release-specific records. Ties are called out.
   */
  type Props = {
    record: PublicRecordSummary;
    as?: "article" | "li" | "div";
    headingLevel?: 2 | 3;
  };
  let { record, as = "article", headingLevel = 3 }: Props = $props();
  const tied = $derived(record.tied_build_ids?.length ?? 0);
  const facts = $derived([
    ...(record.refresh_pending === true ? [m.recordRefreshPending()] : []),
    ...(tied > 0 ? [m.recordTiedCount({ count: tied })] : []),
    ...(record.release == null ? [] : [releaseNumber(record.release)]),
  ]);
</script>

<Card {as} title={record.catalogue_name.formal.first_line} href={recordHref(record)} {headingLevel}>
  {#if record.catalogue_name.formal.second_line}<Text size="sm" tone="muted"
      >{record.catalogue_name.formal.second_line}</Text
    >{/if}
  <StatGroup layout="inline" lead items={recordMeasurements(record)} />
  {#if facts.length > 0}<MetaList items={facts} />{/if}
  {#snippet footer()}
    {#if record.holders.length === 1 && record.holders[0]}
      <BuildMention build={holderBuild(record.holders[0])} layout="block" />
    {:else if record.holders.length > 1}
      <Layout pattern="stack" gap="xs">
        <Layout as="ul" pattern="stack" gap="sm">
          {#each record.holders.slice(0, HOLDER_LIMIT) as holder, index (holder.build_id)}
            <li>
              <BuildMention
                build={holderBuild(holder)}
                layout="block"
                showThumbnail={index === 0}
              />
            </li>
          {/each}
        </Layout>
        {#if record.holders.length > HOLDER_LIMIT}
          <Text size="sm" tone="muted">
            {m.recordMoreHolders({ count: record.holders.length - HOLDER_LIMIT })}
          </Text>
        {/if}
      </Layout>
    {:else}
      <Text size="sm" tone="muted">{m.recordNoHolders()}</Text>
    {/if}
  {/snippet}
</Card>
