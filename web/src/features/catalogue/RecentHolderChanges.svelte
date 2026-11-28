<script lang="ts">
  import type { RecordHolderChange } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import Link from "@/ui/content/Link.svelte";
  import Text from "@/ui/content/Text.svelte";
  import List from "@/ui/data/List.svelte";
  import ListItem from "@/ui/data/ListItem.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import Section from "@/ui/patterns/Section.svelte";
  import BuildMention from "./BuildMention.svelte";
  import { holderBuild, recordHref, recordMeasurements } from "./presentation";

  /**
   * Records that recently changed hands: the record, its new and previous holders, and the
   * deciding value on each side as published. Holders that are no longer public are left out.
   */
  type Props = { changes: RecordHolderChange[] };
  let { changes }: Props = $props();

  const value = (change: RecordHolderChange) => {
    const now = recordMeasurements(change)[0]?.value;
    const before = recordMeasurements({ ...change, metrics: change.previous_metrics })[0]?.value;
    if (now === undefined) return undefined;
    return before === undefined ? now : m.recordsChangeValue({ value: now, previous: before });
  };
</script>

<Section title={m.recordsRecentChanges()}>
  <List label={m.recordsRecentChanges()}>
    {#each changes as change (`${String(change.record_id)}:${change.published_at}`)}
      {@const shown = value(change)}
      <ListItem density="compact">
        {#snippet title()}
          <Link href={recordHref(change)} variant="standalone">{change.catalogue_name.inline}</Link>
        {/snippet}
        {#snippet meta()}
          {#if shown !== undefined}<span>{shown}</span>{/if}
          <span>{m.catalogueDate({ date: change.published_at })}</span>
        {/snippet}
        <Layout pattern="cluster" gap="xs" align="center">
          {#each change.holders as holder (holder.build_id)}
            <BuildMention build={holderBuild(holder)} />
          {/each}
          {#if change.previous_holders.length > 0}
            <Text as="span" size="sm" tone="muted">{m.recordsChangeReplacing()}</Text>
            {#each change.previous_holders as holder (holder.build_id)}
              <BuildMention build={holderBuild(holder)} />
            {/each}
          {/if}
        </Layout>
      </ListItem>
    {/each}
  </List>
</Section>
