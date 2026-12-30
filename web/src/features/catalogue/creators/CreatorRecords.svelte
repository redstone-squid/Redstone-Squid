<script lang="ts">
  import Trophy from "@lucide/svelte/icons/trophy";
  import type { CreatorStats } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Disclosure from "@/ui/data/Disclosure.svelte";
  import EmptyState from "@/ui/feedback/EmptyState.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import RestrictionGroups from "@/features/catalogue/records/RestrictionGroups.svelte";

  /** The records a creator's or a name's builds hold: those over many sizes, then by group, held now first. */
  type Props = { stats: CreatorStats };
  let { stats }: Props = $props();

  // Records beyond these sit in a disclosure, so a prolific holder's list stays short.
  const ROWS_SHOWN = 8;
  const groupsShown = $derived(Math.max(0, ROWS_SHOWN - stats.multi_size_records.length));
</script>

<Section id="records" title={m.creatorRecordsHeld()}>
  {#if stats.records.length + stats.multi_size_records.length === 0}
    <EmptyState icon={Trophy} title={m.creatorRecordsNone()} />
  {:else}
    <Layout pattern="stack" gap="sm">
      <RestrictionGroups
        groups={stats.records.slice(0, groupsShown)}
        spans={stats.multi_size_records.slice(0, ROWS_SHOWN)}
        holders={stats.record_holders}
      />
      {#if stats.records.length > groupsShown || stats.multi_size_records.length > ROWS_SHOWN}
        <Disclosure summary={m.creatorRecordsMore()}>
          <RestrictionGroups
            groups={stats.records.slice(groupsShown)}
            spans={stats.multi_size_records.slice(ROWS_SHOWN)}
            holders={stats.record_holders}
          />
        </Disclosure>
      {/if}
    </Layout>
  {/if}
</Section>
