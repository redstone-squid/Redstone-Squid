<script lang="ts">
  import Trophy from "@lucide/svelte/icons/trophy";
  import type { CreatorStats } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Text from "@/ui/content/Text.svelte";
  import Card from "@/ui/data/Card.svelte";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import { recordHref } from "./presentation";

  /** The headline records a creator's or a name's builds hold now. */
  type Props = { stats: CreatorStats };
  let { stats }: Props = $props();

  // Records beyond these sit in a disclosure, so a prolific holder's list stays short.
  const RECORDS_SHOWN = 6;
</script>

{#snippet recordTiles(records: CreatorStats["records_held"])}
  <Layout as="ul" pattern="grid" gap="sm">
    {#each records as record (record.id)}
      <Card
        as="li"
        padding="sm"
        title={record.catalogue_name.formal.first_line}
        href={recordHref({ ...record, record_id: record.id })}
      >
        {#if record.catalogue_name.formal.second_line}
          <Text size="sm" tone="muted">{record.catalogue_name.formal.second_line}</Text>
        {/if}
      </Card>
    {/each}
  </Layout>
{/snippet}

<Section id="records" title={m.creatorRecordsHeld()}>
  <Layout pattern="stack" gap="sm">
    {#if stats.records_held.length === 0}
      <EmptyState icon={Trophy} title={m.creatorRecordsNone()} />
    {:else}
      {@render recordTiles(stats.records_held.slice(0, RECORDS_SHOWN))}
      {#if stats.records_held.length > RECORDS_SHOWN}
        <Disclosure summary={m.creatorRecordsMore()}>
          {@render recordTiles(stats.records_held.slice(RECORDS_SHOWN))}
        </Disclosure>
      {/if}
    {/if}
  </Layout>
</Section>
