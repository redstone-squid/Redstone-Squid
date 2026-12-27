<script lang="ts">
  import type { RecordHolderChange } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import MetaList from "@/ui/content/MetaList.svelte";
  import Text from "@/ui/content/Text.svelte";
  import Timestamp from "@/ui/content/Timestamp.svelte";
  import Card from "@/ui/data/Card.svelte";
  import Layout from "@/ui/layout/Layout.svelte";
  import BuildPreview from "@/features/catalogue/builds/BuildPreview.svelte";
  import { holderBuild } from "@/features/catalogue/builds/presentation";
  import { changeValue, groupChanges, holderSides } from "./holder-changes";
  import { recordHref } from "./presentation";
  import RecordHolder from "./RecordHolder.svelte";

  /**
   * The builds that most recently took records, a card each. A build usually takes several
   * records at once, so its card names the one with the shortest name and counts the rest.
   * Builds that are no longer public are left out.
   */
  type Props = {
    changes: RecordHolderChange[];
    /** The most cards to show. */
    limit: number;
    /** Whether the first card is likely the page's largest image. */
    priority?: boolean;
  };
  let { changes, limit, priority = false }: Props = $props();

  const cards = $derived(
    groupChanges(
      changes.filter((change) => holderSides(change).added.length > 0),
      (change) => JSON.stringify(holderSides(change).added.map((holder) => holder.build_id)),
    )
      .flatMap(([change, ...others]) =>
        change === undefined
          ? []
          : [
              {
                change,
                others: others.length,
                holders: holderSides(change).added.map(holderBuild),
              },
            ],
      )
      .slice(0, limit),
  );
</script>

<!-- Three fill a wide row; a phone scrolls them sideways, so they don't bury what follows. -->
<Layout as="ul" pattern="strip" min="card">
  {#each cards as { change, others, holders }, index (change.record_id)}
    {@const [build] = holders}
    {@const value = changeValue(change)}
    <Card as="li" title={change.catalogue_name.inline} href={recordHref(change)}>
      {#snippet media()}
        {#if build}<BuildPreview {build} priority={priority && index === 0} />{/if}
      {/snippet}
      {#if value !== undefined}
        <Text weight="semibold" numeric
          >{#if typeof value === "object"}<Timestamp {...value} />{:else}{value}{/if}</Text
        >
      {/if}
      <RecordHolder {holders} linked={false} />
      <MetaList
        items={[
          m.catalogueDate({ date: change.published_at }),
          ...(others > 0 ? [m.homeRecordsOthers({ count: others })] : []),
        ]}
      />
    </Card>
  {/each}
</Layout>
