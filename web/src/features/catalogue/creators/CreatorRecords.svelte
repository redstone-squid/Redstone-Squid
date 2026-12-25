<script lang="ts">
  import Trophy from "@lucide/svelte/icons/trophy";
  import type { CreatorStats } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import RecordFamilies from "@/features/catalogue/records/RecordFamilies.svelte";

  /** The records a creator's or a name's builds hold, by family, those held now first. */
  type Props = { stats: CreatorStats };
  let { stats }: Props = $props();

  // Families beyond these sit in a disclosure, so a prolific holder's list stays short.
  const FAMILIES_SHOWN = 8;
</script>

<Section id="records" title={m.creatorRecordsHeld()}>
  {#if stats.records.length === 0}
    <EmptyState icon={Trophy} title={m.creatorRecordsNone()} />
  {:else}
    <Layout pattern="stack" gap="sm">
      <RecordFamilies
        families={stats.records.slice(0, FAMILIES_SHOWN)}
        holders={stats.record_holders}
      />
      {#if stats.records.length > FAMILIES_SHOWN}
        <Disclosure summary={m.creatorRecordsMore()}>
          <RecordFamilies
            families={stats.records.slice(FAMILIES_SHOWN)}
            holders={stats.record_holders}
          />
        </Disclosure>
      {/if}
    </Layout>
  {/if}
</Section>
