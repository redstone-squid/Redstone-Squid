<script lang="ts">
  import Trophy from "@lucide/svelte/icons/trophy";
  import type { CreatorStats } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import RecordFamilies from "@/features/catalogue/records/RecordFamilies.svelte";

  /** The records a creator's or a name's builds hold: those over many sizes, then by family, held now first. */
  type Props = { stats: CreatorStats };
  let { stats }: Props = $props();

  // Records beyond these sit in a disclosure, so a prolific holder's list stays short.
  const ROWS_SHOWN = 8;
  const familiesShown = $derived(Math.max(0, ROWS_SHOWN - stats.span_records.length));
</script>

<Section id="records" title={m.creatorRecordsHeld()}>
  {#if stats.records.length + stats.span_records.length === 0}
    <EmptyState icon={Trophy} title={m.creatorRecordsNone()} />
  {:else}
    <Layout pattern="stack" gap="sm">
      <RecordFamilies
        families={stats.records.slice(0, familiesShown)}
        spans={stats.span_records.slice(0, ROWS_SHOWN)}
        holders={stats.record_holders}
      />
      {#if stats.records.length > familiesShown || stats.span_records.length > ROWS_SHOWN}
        <Disclosure summary={m.creatorRecordsMore()}>
          <RecordFamilies
            families={stats.records.slice(familiesShown)}
            spans={stats.span_records.slice(ROWS_SHOWN)}
            holders={stats.record_holders}
          />
        </Disclosure>
      {/if}
    </Layout>
  {/if}
</Section>
